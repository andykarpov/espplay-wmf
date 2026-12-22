"""ESP32 (ZiFi32 audio stream player) on the SPI of TS-Conf, for ESPPLAY.WMF.

The register protocol of ZiFi32 (ports #77 chip select, #57 data; SPI
commands WR_REGS / RD_REGS / WR_DATA / W_END) and a model of the player of
pentevo/esp32/src/main/audio_stream.cpp (tslabs/zx-evo): a 512 KB input ring that the decoder drains
at the byte rate of the stream, the state block of AUDIO_GET_STATE. With urlfile_cmd: AUDIO_URL_FILE
(0x9A, the Korochinskiy firmware PR #8): a file of url_files read with HTTP ranges (seek by FLUSH,
ENDED at its end), a URL not in url_files a stream without a length.

The tracker (tracker.cpp of the Korochinskiy firmware 2026.12.08): the stream
loaders of XM / MOD / S3M (0xAB / 0xAC / 0xAD: the first part with DATA_OFFSET
= the file size, then 0; the ESP answers M2S with the offset and size of the
part it takes, READY after it, the handle after the last one, BUSY while the
song is measured; 0xAD jumps to another offset after the first part, as the
parser of the firmware follows the parapointers), objects (MAKE / WRITE_OBJECT,
UNZIP of XMZ, TRACK_INIT of XM / MOD / S3M; handles from 0, the lowest free),
TRACK_SET_PARAMS (one pass), PLAY / STOP (the position kept), GET_INFO,
KILL_OBJECTS, BREAK. The module plays 882 samples a frame.
track_new (2026.12.15, tracker.cpp of 4f568c8): XMZ_STREAM_LOAD 0xAE (the packed
file part after part, unpacked and built after the last one; a DATA_SIZE of 0
refused before anything else), a DATA_SIZE over the end of the file cut, not
refused, DATA_OFFSET = 0xFFFFFFFF when the module is built, 0xAD to its end: the
parts follow s3m_walk (a jump to the end of the file, then back). False: the
firmware of 2026.12.08 (no 0xAE, 0xAD not usable); None: the same, 0xAE not answered.
"""
import struct
import zlib

from wcsim import Sim

SPI_DATA, SPI_CTRL = 0x57, 0x77
CS_ON, CS_OFF = 0x13, 0x03
WR_REGS, RD_REGS, WR_DATA, W_END = 1, 2, 3, 7

ST_IDLE, ST_READY, ST_BUSY, ST_M2S = 0, 1, 2, 3
ERR_INV_COMMAND, ERR_INV_STATE, ERR_INV_SIZE = 0x80, 0x82, 0x84

A_IDLE, A_WAIT, A_PLAY, A_DRAIN, A_ENDED, A_ERROR = range(6)
IN_SIZE = 512 * 1024


class EspSim(Sim):
    def __init__(self, wmf, data, name=b"test.mp3", esp=True, audio=True,
                 rate=44100, channels=2, bits=0, total=0, byte_rate=None,
                 seekable=True, busy_polls=2, fmt_found=None, fail=0, late_push=(), late_polls=70000,
                 lost_wend=(), rearm=False, bitrate=0,
                 radio_meta=None, radio_fail=0, connect_frames=10, net=2, wifi=None,
                 urlfile_cmd=False, url_files=None, fetch_rate=None, readahead=0, pcm_lag=0,
                 vis=None, track_total=44100 * 20, measure_polls=50, track_fail=None, track_new=True, **kw):
        # AUDIO_GET_VIS (0x9B, the Korochinskiy firmware): None = not there (INV_COMMAND),
        # else frame -> (16 band levels, peak L, peak R), 0.5 dB steps, 120 = 0 dB
        self.vis = vis
        self.vis_polls = []             # the frames of the AUDIO_GET_VIS commands
        # the tracker: the samples of one pass of a module, status reads BUSY while
        # the song is measured after the last part, (part number, error) refused
        self.track_total = track_total
        self.measure_polls = measure_polls
        self.track_fail = track_fail
        self.track_new = track_new
        self.objs = {}                  # handle -> dict(type, data)
        self.init_types = []            # object types TRACK_INIT made a module of
        self.first_h = 0                # find_avail_handle: the lowest free, from 0
        self.tstream = None             # the stream load going on
        self.tparts = []                # (command, offset, size) of every stream part
        self.track = None               # handle of the module loaded / playing
        self.t_play = False
        self.t_samples = 0
        self.t_maxloop = 0
        self.t_cmds = []                # the tracker commands in order
        self.modules = []               # the bytes of every module built
        self.vis_seq = 0
        self.esp = esp                  # an ESP answers on the SPI at all
        self.audio = audio              # its firmware has the audio player
        self.rate = rate
        self.channels = channels
        self.bits_ = bits
        self.total = total
        self.byte_rate = byte_rate or 16000
        self.seekable = seekable
        self.busy_polls = busy_polls
        # the receiver task of the ESP arms its DMA late on these PUSHes (0 = the
        # first): M2S only after late_polls status reads, data sent before that
        # is lost, and a PUSH while the DMA is armed gets no M2S (one RX at a time)
        self.late_push = set(late_push)
        self.late_polls = late_polls
        self.pushes = 0
        self.lost_wend = set(lost_wend)     # the W_END of these PUSHes is not seen (once)
        self.wends = 0
        self.arm_in = 0
        self.armed = False
        self.queued = None              # size of a PUSH queued behind the armed DMA
        # the firmware of 0d4e52c: a PUSH while the DMA is armed gets M2S again and
        # the armed DMA takes its data (type and size read at the W_END)
        self.rearm = rearm
        self.fmt_found = fmt_found
        self.bitrate = bitrate          # ESP_REG_AUDIO_BITRATE (AAC)
        # radio: {frame after AUDIO_URL: (station, title)} (UTF-8), the error of a dead URL
        self.radio_meta = radio_meta or {}
        # AUDIO_URL_FILE: {url: (length, ranges, tag bytes before the audio)}
        self.urlfile_cmd = urlfile_cmd
        self.url_files = url_files or {}
        self.fetch_rate = fetch_rate        # bytes per frame from the network
        # dr_mp3 of the ESP: it takes up to readahead bytes out of the ring when it
        # holds under 16 KB (POS jumps by those), its average bitrate counts only
        # the bytes decoded; pcm_lag frames decoded but not played (the PCM ring)
        self.readahead = readahead
        self.pcm_lag = pcm_lag
        self.u_io = 0
        self.ufile = False
        self.u_len = self.u_tag = self.u_pos = self.u_dec = self.u_off0 = 0
        self.u_ranges = False
        self.url_offsets = []               # DATA_OFFSET at every AUDIO_URL_FILE
        self.flushes = []                   # offsets of the FLUSHes of a URL file
        self.end_in_url = False             # AUDIO_END sent to a URL file (it would cut it)
        self.radio_fail = radio_fail
        self.connect_frames = connect_frames
        self.radio = False
        self.radio_t = 0
        self.urls = []
        self.url = b""
        self.xfer = None
        self.meta = [b"", b""]
        self.meta_seq = 0
        self.net = net                  # NETSTATE: 2 connected
        self.wifi = wifi                # (ssid, password) AP_CONNECT accepts
        self.ap = [b"", b""]
        self.joins = []
        self.fail = fail                # an error code: the decoder refuses the stream
        self.regs = bytearray(64)
        self.cs = False
        self.spi = bytearray()          # bytes of the current CS frame (out)
        self.rd_ptr = None
        self.data_rx = None
        self.busy_left = 0
        self.a_state = A_IDLE
        self.a_fmt = 0
        self.a_end = False
        self.paused = False
        self.atten = 0
        self.ring = 0                   # bytes buffered
        self.consumed = 0               # bytes decoded since START / FLUSH
        self.played = 0
        self.esp_streams = []           # (offset of FLUSH or None, bytes) per START / FLUSH
        self.cur = None
        self.cmds = []
        self.vols = []
        self.start_fmts = []
        self.refused = 0
        self.opened = False
        self.underruns = 0              # the ring ran empty while playing, before END
        super().__init__(wmf, data, name=name, **kw)

    # -- ports ------------------------------------------------------------
    def port_in(self, port):
        if (port & 0xFF) == SPI_DATA:
            if not self.esp or not self.cs:
                return 0xFF
            if self.rd_ptr is None:
                return 0xFF                # a dummy read
            if self.rd_skip:
                self.rd_skip -= 1
                return 0xFF
            r = self.read_reg(self.rd_ptr)
            self.rd_ptr += 1
            return r
        return super().port_in(port)

    def port_out(self, port, value):
        p = port & 0xFF
        if p == SPI_CTRL:
            on = value == CS_ON
            if self.cs and not on:
                self.cs_end()
            if on and not self.cs:
                self.spi = bytearray()
                self.rd_ptr = None
                self.rd_skip = 0
            self.cs = on
            return
        if p == SPI_DATA:
            if not self.cs or not self.esp:
                return
            self.spi.append(value)
            if len(self.spi) == 2 and self.spi[0] == RD_REGS:
                self.rd_ptr = self.spi[1]
                self.rd_skip = 2          # the two dummy reads of RD_REGS
            return
        return super().port_out(port, value)

    def read_reg(self, r):
        if r == 1 and self.arm_in > 0:
            self.arm_in -= 1
            if not self.arm_in:
                self.armed = True
                self.regs[1] = ST_M2S
            return self.regs[1]
        if r == 1 and self.busy_left > 0:
            self.busy_left -= 1
            return ST_BUSY
        return self.regs[r & 63]

    def cs_end(self):
        outs = self.spi
        if not outs:
            return
        cmd = outs[0]
        if cmd == WR_REGS and len(outs) >= 2:
            a = outs[1]
            for i, v in enumerate(outs[2:]):
                self.regs[(a + i) & 63] = v
            if a == 0 and len(outs) >= 3:
                self.command(outs[2])
        elif cmd == WR_DATA:
            self.data_rx = bytes(outs[1:])
        elif cmd == W_END:
            k = self.wends
            self.wends += 1
            if k in self.lost_wend:
                return                  # missed: the DMA stays armed, status M2S
            self.push_done()

    # -- the player -------------------------------------------------------
    def status(self, s):
        self.regs[1] = s
        self.busy_left = self.busy_polls

    def put_state(self):
        r = self.regs
        uf_seek = self.ufile and self.u_ranges and self.opened and self.u_len
        flags = (1 if (self.seekable and self.opened and not self.radio) or uf_seek else 0) | (2 if self.paused else 0) | \
            (4 if self.a_end else 0) | (8 if self.radio else 0) | \
            (0x10 if self.radio and self.a_state == A_WAIT else 0) | (0x20 if self.ufile else 0)
        r[0x10] = self.a_state
        r[0x11] = (self.fmt_found or self.a_fmt) if self.opened else 0
        r[0x12] = self.channels if self.opened else 0
        r[0x13] = flags
        struct.pack_into("<IIIII", r, 0x14, IN_SIZE - self.ring, self.rate if self.opened else 0,
                         self.played & 0xFFFFFFFF, self.total if self.opened else 0, self.ring)
        struct.pack_into("<HBBIB", r, 0x28, 0, self.regs[0x2A] if self.a_state == A_ERROR else 0,
                         self.bits_ if self.opened else 0, self.url_bitrate() if self.opened else 0,
                         self.meta_seq & 0xFF)
        known = self.ufile and self.radio_t >= self.connect_frames
        struct.pack_into("<II", r, 0x31, self.u_len if known else 0,
                         max(self.u_io, self.u_dec) if self.ufile else 0)

    def command(self, c):
        self.cmds.append(c)
        if self.arm_in:                 # the late DMA got armed before this command came
            self.arm_in = 0
            self.armed = True
        if not self.audio and 0x90 <= c <= 0x97:
            self.status(ERR_INV_COMMAND)
            return
        if c in (0x90, 0x96, 0x98):                      # START / STOP / URL end a radio
            self.radio = False
            self.ufile = False
            self.meta = [b"", b""]
            self.meta_seq += 1
        if c in (0x13, 0x14):                            # SET_AP_NAME / PWD
            n = self.regs[2]
            self.ap[c - 0x13] = bytes(self.regs[3:3 + n])
            self.status(ST_READY)
            return
        if c == 0x16:                                    # AP_CONNECT
            self.joins.append(tuple(self.ap))
            if self.wifi and tuple(x.encode() for x in self.wifi) == tuple(self.ap):
                self.net = 2
            self.status(ST_READY)
            return
        if c == 0x11:                                    # NETSTATE
            self.regs[2] = self.net
            self.status(ST_READY)
            return
        if c == 0x18:                                    # SET_URL: DMA like PUSH
            self.push_n = struct.unpack_from("<I", self.regs, 3)[0]
            self.xfer = "url"
            self.armed = True
            self.regs[1] = ST_M2S
            self.busy_left = self.busy_polls
            return
        if c == 0x98:                                    # AUDIO_URL
            assert self.url, "AUDIO_URL without a URL"
            if self.net != 2:
                self.radio_fail = self.radio_fail or 0xC2
            self.urls.append(self.url)
            self.start_fmts.append(self.regs[2])
            self.a_state = A_WAIT
            self.ring = self.consumed = self.played = 0
            self.a_end = self.paused = False
            self.opened = False
            self.radio = True
            self.radio_t = 0
            self.cur = [None, bytearray()]
            self.esp_streams.append(self.cur)
            self.put_state()
            self.status(ST_READY)
            return
        if c == 0x9A:                                    # AUDIO_URL_FILE
            if not self.urlfile_cmd:
                self.status(ERR_INV_COMMAND)
                return
            assert self.url, "AUDIO_URL_FILE without a URL"
            off = struct.unpack_from("<I", self.regs, 7)[0]
            self.url_offsets.append(off)
            self.urls.append(self.url)
            self.start_fmts.append(self.regs[2])
            self.a_state = A_WAIT
            self.ring = self.consumed = self.played = 0
            self.a_end = self.paused = False
            self.opened = False
            self.radio = self.ufile = True
            self.radio_t = 0
            self.u_len, self.u_ranges, self.u_tag = self.url_files.get(self.url, (0, False, 0))
            self.u_pos = self.u_dec = self.u_off0 = self.u_io = off
            self.meta = [b"", b""]
            self.meta_seq += 1
            self.cur = [None, bytearray()]
            self.esp_streams.append(self.cur)
            self.put_state()
            self.status(ST_READY)
            return
        if c == 0x9B:                                    # AUDIO_GET_VIS
            self.vis_polls.append(self.frame)
            if self.vis is None:
                self.status(ERR_INV_COMMAND)
                return
            bands, pl, pr = self.vis(self.frame)
            self.vis_seq = (self.vis_seq + 1) & 0xFF
            self.regs[0x10:0x24] = bytes(list(bands) + [pl, pr, 1, self.vis_seq])
            self.status(ST_READY)
            return
        if c == 0x99:                                    # GET_META
            m = self.meta[1 if self.regs[2] else 0][:56]
            self.regs[2] = len(m)
            self.regs[3:3 + len(m)] = m
            self.status(ST_READY)
            return
        if c == 0x90:                                    # START
            self.a_fmt = self.regs[2]
            self.start_fmts.append(self.a_fmt)
            self.a_state = A_WAIT
            self.ring = self.consumed = self.played = 0
            self.a_end = self.paused = False
            self.opened = False
            self.cur = [None, bytearray()]
            self.esp_streams.append(self.cur)
        elif c == 0x91:                                  # PUSH
            n = struct.unpack_from("<I", self.regs, 3)[0]
            if self.a_state not in (A_WAIT, A_PLAY) or self.a_end:
                self.put_state()
                self.status(ERR_INV_STATE)
                return
            if not 0 < n <= 16384 or n > IN_SIZE - self.ring:
                self.refused += 1
                self.put_state()
                self.status(ERR_INV_SIZE)
                return
            if self.rearm and self.armed:
                self.push_n = n
                self.data_rx = None
                self.regs[1] = ST_M2S
                return
            if self.armed or self.arm_in:
                # queued behind the armed DMA (the rx queue of 2e9589d): the
                # command handler says BUSY over the M2S of the armed one; it
                # arms when that one is done
                self.queued = n
                self.regs[1] = ST_BUSY
                return
            self.push_n = n
            k = self.pushes
            self.pushes += 1
            if k in self.late_push:
                self.arm_in = self.late_polls
                return
            self.armed = True
            self.regs[1] = ST_M2S
            self.busy_left = self.busy_polls
            return
        elif c == 0x92:                                  # END
            self.a_end = True
            if self.ufile:
                self.end_in_url = True
        elif c == 0x93 and self.ufile:                   # FLUSH of a URL file: a new request
            off = struct.unpack_from("<I", self.regs, 7)[0]
            if not (self.u_ranges and self.opened and self.u_len) or self.a_state == A_ERROR:
                self.put_state()
                self.status(ERR_INV_STATE)
                return
            self.flushes.append(off)
            self.u_pos = self.u_dec = self.u_off0 = self.u_io = off
            self.ring = self.consumed = self.played = 0
            self.a_state = A_WAIT
            self.a_end = False
            self.radio_t = 0
        elif c == 0x93:                                  # FLUSH
            off = struct.unpack_from("<I", self.regs, 7)[0]
            self.ring = self.consumed = self.played = 0
            self.a_state = A_WAIT
            self.a_end = False
            self.cur = [off, bytearray()]
            self.esp_streams.append(self.cur)
        elif c == 0x94:                                  # PAUSE
            self.paused = bool(self.regs[2])
        elif c == 0x95:                                  # VOLUME
            self.atten = self.regs[2]
            self.vols.append(self.atten)
        elif c == 0x96:                                  # STOP
            self.a_state = A_IDLE
            self.ring = 0
        elif c == 0x97:                                  # GET_STATE
            pass
        elif 0xA0 <= c <= 0xAE or c in (0xE0, 0xE1, 0xE4, 0xEF, 0xF2):
            self.tracker(c)
            return
        elif c == 0x02:                                  # GET_VER
            self.regs[2] = 1
            self.regs[3:5] = b"\x0a\x00"
            self.regs[5:8] = bytes([0, 6, 4])
        else:
            self.status(ERR_INV_COMMAND)
            return
        self.put_state()
        self.status(ST_READY)

    # -- the tracker ----------------------------------------------------
    def free_handle(self):
        """mem_obj.cpp find_avail_handle: the lowest free handle; 0 after KILL_OBJECTS."""
        h = self.first_h
        while h in self.objs:
            h += 1
        return h

    @staticmethod
    def s3m_walk(total):
        """What the S3M parser reads, in its order: [start, end) of the file."""
        q = total * 3 // 4
        return [[0, 0x60], [q, total], [0x60, q]]

    def tracker(self, c):
        r = self.regs
        self.t_cmds.append(c)
        size = struct.unpack_from("<I", r, 3)[0]
        off = struct.unpack_from("<I", r, 7)[0]
        h = r[0x0B]
        if c == 0xAE and not self.track_new:
            if self.track_new is None:
                self.regs[1] = ST_BUSY
            else:
                self.status(ERR_INV_COMMAND)
            return
        if 0xAB <= c <= 0xAE:                            # XM / MOD / S3M / XMZ_STREAM_LOAD
            if not size:                                  # before anything else
                self.status(ERR_INV_SIZE)
                return
            if off:                                       # a new module: off = its size
                if self.tstream is not None:
                    self.status(ERR_INV_STATE)
                    return
                self.tstream = dict(cmd=c, total=off, pos=0, data=bytearray())
                if c == 0xAD and self.track_new:
                    self.tstream.update(walk=self.s3m_walk(off), data=bytearray(off), got=0)
            elif self.tstream is None or self.tstream["cmd"] != c:
                self.status(ERR_INV_STATE)
                return
            s = self.tstream
            if c == 0xAD and not self.track_new and not off and not s.get("jumped"):
                # the S3M parser of 2026.12.08 goes along the parapointers
                # (xm_host_stream_take_at): the next part asked for is not the
                # next in the file, and the host never knows its size or the end
                s["pos"] = 0x60
                s["jumped"] = True
            left = s["total"] - s["pos"]
            if self.track_new:
                size = min(size, (left + 3) & ~3)
            if not size or size > (left + 3) & ~3 or size & 3:
                self.tstream = None
                self.status(ERR_INV_SIZE)
                return
            k = len(self.tparts)
            self.tparts.append((c, s["pos"], size))
            if self.track_fail and self.track_fail[0] == k:
                self.tstream = None
                self.status(self.track_fail[1])
                return
            struct.pack_into("<II", r, 3, size, s["pos"])
            self.push_n = size
            self.xfer = "tstream"
            self.armed = True
            self.regs[1] = ST_M2S
            self.busy_left = self.busy_polls
            return
        if c == 0xEF:                                    # BREAK
            self.tstream = None
            self.status(ST_READY)
            return
        if c == 0xE0:                                    # MAKE_OBJECT
            hh = self.free_handle()
            self.objs[hh] = dict(type=r[2], data=bytearray(size))
            r[0x0B] = hh
            self.status(ST_READY)
            return
        if c == 0xE1:                                    # WRITE_OBJECT
            if h not in self.objs or off + size > len(self.objs[h]["data"]):
                self.status(ERR_INV_STATE)
                return
            self.push_n = size
            self.w_obj = (h, off)
            self.xfer = "wobj"
            self.armed = True
            self.regs[1] = ST_M2S
            self.busy_left = self.busy_polls
            return
        if c == 0xF2:                                    # UNZIP: 4 bytes of the size, zlib
            o = self.objs.get(h)
            if not o or o["type"] != 8:
                self.status(ERR_INV_STATE)
                return
            d = bytes(o["data"])
            n = struct.unpack_from("<I", d)[0]
            x = zlib.decompress(d[4:])
            assert len(x) == n, "XMZ: unpacked size"
            self.objs[h] = dict(type=r[2], data=bytearray(x))
            self.status(ST_READY)
            self.busy_left = self.measure_polls
            return
        if c == 0xA0:                                    # TRACK_INIT
            o = self.objs.get(h)
            if not o or o["type"] not in (5, 10, 12):    # XM, MOD, S3M
                self.status(0x87)                       # ESP_ERR_INV_HANDLE
                return
            self.modules.append(bytes(o["data"]))
            self.init_types.append(o["type"])
            o["type"] = {5: 9, 10: 11, 12: 13}[o["type"]]   # XMC, MDC, S3C
            self.track = h
            self.t_samples = 0
            self.t_maxloop = 0
            self.status(ST_READY)
            self.busy_left = self.measure_polls
            return
        if c == 0xE4:                                    # KILL_OBJECTS
            self.objs = {}
            self.track = None
            self.t_play = False
            self.status(ST_READY)
            return
        if c == 0xA2:                                    # TRACK_STOP
            self.t_play = False
            self.status(ST_READY)
            return
        if h != self.track or self.track is None:
            self.status(0x88)                           # INV_XM_HANDLE
            return
        if c == 0xA6:                                    # SET_PARAMS
            self.t_maxloop = r[0x3A]
        elif c == 0xA1:                                  # PLAY
            if self.t_play:
                self.status(ERR_INV_STATE)
                return
            self.t_play = True
        elif c == 0xA8:                                  # GET_INFO
            smp = self.t_samples
            struct.pack_into("<BBBBBIHHBI", r, 0x28, 0x21 if self.t_play else 0x20, 1,
                             smp // 88200, 10 + smp // 88200, (smp // 1378) % 64, smp, 125, 6,
                             0, self.track_total)
        else:
            self.status(ERR_INV_COMMAND)
            return
        self.status(ST_READY)

    def push_done(self):
        if not self.armed or self.data_rx is None:
            if not self.armed:
                self.data_rx = None     # nothing armed: the data is lost
            return
        self.armed = False
        if self.xfer in ("tstream", "wobj"):
            x = self.xfer
            self.xfer = None
            assert len(self.data_rx) == (self.push_n + 3) & ~3, \
                "%s: %d bytes sent for DATA_SIZE %d" % (x, len(self.data_rx), self.push_n)
            if x == "wobj":
                hh, off = self.w_obj
                d = self.data_rx[:self.push_n]
                self.objs[hh]["data"][off:off + len(d)] = d
                self.data_rx = None
                self.status(ST_READY)
                return
            s = self.tstream
            n = min(self.push_n, s["total"] - s["pos"])
            d = self.data_rx[:n]
            self.data_rx = None
            if "walk" in s:
                # the parser takes what it wants of the part, then asks further
                a, b, w = s["pos"], s["pos"] + n, s["walk"]
                while w and a <= w[0][0] < b:
                    p, e = w[0][0], min(b, w[0][1])
                    s["data"][p:e] = d[p - a:e - a]
                    s["got"] += e - p
                    w[0][0] = e
                    if e < w[0][1]:
                        break
                    w.pop(0)
                if w:
                    s["pos"] = w[0][0]
                    self.status(ST_READY)
                    return
                assert s["got"] == s["total"]
            else:
                s["data"] += d
                s["pos"] += n
                if s["pos"] < s["total"]:
                    self.status(ST_READY)
                    return
            if s["cmd"] == 0xAE:
                x = zlib.decompress(bytes(s["data"][4:]))
                assert len(x) == struct.unpack_from("<I", s["data"])[0], "XMZ: unpacked size"
                s["data"] = x
            if self.track_new:
                struct.pack_into("<I", self.regs, 7, 0xFFFFFFFF)
            hh = self.free_handle()
            self.objs[hh] = dict(type=9, data=s["data"])
            self.modules.append(bytes(s["data"]))
            self.tstream = None
            self.track = hh
            self.t_samples = 0
            self.t_maxloop = 0
            self.regs[0x0B] = hh
            self.status(ST_READY)
            self.busy_left = self.measure_polls     # the song measured
            return
        d = self.data_rx[:self.push_n]
        if self.xfer == "url":
            self.xfer = None
            assert len(self.data_rx) == (self.push_n + 3) & ~3, "SET_URL not padded to 4"
            self.url = bytes(d)
            self.data_rx = None
            self.status(ST_READY)
            return
        assert len(d) == self.push_n, ("PUSH: %d bytes sent, %d announced" % (len(self.data_rx), self.push_n))
        # the DMA of the ESP32-S3 takes words: the host pads to a multiple of 4
        assert len(self.data_rx) == (self.push_n + 3) & ~3, ("PUSH of %d bytes sent as %d" % (self.push_n, len(self.data_rx)))
        self.cur[1] += d
        self.ring += len(d)
        self.data_rx = None
        self.put_state()
        if self.queued is not None:
            self.push_n = self.queued
            self.queued = None
            self.pushes += 1
            self.armed = True
            self.regs[1] = ST_M2S
            return
        self.status(ST_READY)

    def new_frame(self):
        super().new_frame()
        f = getattr(self, "on_frame", {}).get(self.frame)
        if f:
            f()
        if self.t_play:
            self.t_samples += 882
            if self.t_maxloop and self.t_samples >= self.track_total * self.t_maxloop:
                self.t_samples = self.track_total * self.t_maxloop
                self.t_play = False             # the pass is over: auto stop
        if self.ufile and not self.paused:
            self.url_frame()
            return
        if self.radio and not self.paused:
            self.radio_t += 1
            if self.a_state == A_WAIT and self.radio_t >= self.connect_frames:
                if self.radio_fail:
                    self.a_state = A_ERROR
                    self.regs[0x2A] = self.radio_fail
                    self.put_state()
                    return
                self.a_state = A_PLAY
                self.opened = True
            if self.radio_t in self.radio_meta:
                st, ti = self.radio_meta[self.radio_t]
                self.meta = [st.encode(), ti.encode()]
                self.meta_seq += 1
            if self.a_state == A_PLAY:
                self.played += self.rate // 50
            return
        if self.a_state in (A_WAIT, A_PLAY, A_DRAIN) and not self.paused:
            if self.a_state == A_WAIT and self.a_end and not self.ring:
                self.fail = self.fail or 0xC1   # the ESP: no headers, the decoder refuses
            if self.a_state == A_WAIT and self.fail and (self.ring >= 4096 or self.a_end):
                self.a_state = A_ERROR
                self.regs[0x2A] = self.fail
                self.put_state()
                return
            if self.a_state == A_WAIT and self.ring >= 4096 or (self.a_state == A_WAIT and self.a_end and self.ring):
                self.a_state = A_PLAY
                self.opened = True
            if self.a_state in (A_PLAY, A_DRAIN):
                if self.ring < self.byte_rate // 50 and not self.a_end and self.a_state == A_PLAY:
                    self.underruns += 1
                d = min(self.ring, self.byte_rate // 50)
                self.ring -= d
                self.consumed += d
                self.played = self.consumed * self.rate // self.byte_rate
                if self.ring == 0 and self.a_end:
                    self.a_state = A_ENDED

    def url_bitrate(self):
        """The average of the ESP (audio_core.c): every byte the decoder took since
        the start / FLUSH, the tag too, per second of sound, after the first second."""
        if not self.ufile or not self.bitrate:
            return self.bitrate
        if self.played < self.rate:
            return 0
        lag = self.pcm_lag if self.played else 0
        return (self.u_dec - self.u_off0) * 8 * self.rate // (self.played + lag)

    def url_frame(self):
        """AUDIO_URL_FILE: connect_frames to the headers, then the network fills
        the ring (to the end of the file); the decoder plays after 64 KB, skips
        the tag first, ENDED when the file is out."""
        self.radio_t += 1
        if self.radio_t < self.connect_frames:
            return
        net = self.fetch_rate or 4 * self.byte_rate // 50
        n = min(net, IN_SIZE - self.ring)
        if self.u_len:
            n = min(n, self.u_len - self.u_pos)
        self.ring += n
        self.u_pos += n
        if self.u_len and self.u_pos >= self.u_len:
            self.a_end = True
        if self.a_state == A_WAIT and (self.ring >= 65536 or (self.a_end and self.ring)):
            self.a_state = A_PLAY
            self.opened = True
        if self.a_state in (A_PLAY, A_DRAIN):
            if self.u_dec < self.u_tag:
                d = min(self.ring, self.u_tag - self.u_dec)
                self.ring -= d
                self.u_dec += d
                if self.u_dec < self.u_tag:
                    return
            d = min(self.ring, self.byte_rate // 50)
            self.ring -= d
            self.u_dec += d
            self.consumed += d
            self.played = self.consumed * self.rate // self.byte_rate
            if self.readahead and max(self.u_io, self.u_dec) - self.u_dec < 16384:
                self.u_io = self.u_dec + min(self.readahead, self.ring)
            if self.ring == 0 and self.a_end:
                self.a_state = A_ENDED
