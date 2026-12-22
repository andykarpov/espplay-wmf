"""ESPPLAY.WMF: modules (XM, XMZ, S3M, MOD) on the tracker of the ESP model
(espsim.py): the parts of the stream loaders, S3M and XMZ on the firmware
of 2026.12.15 (streams) and of 2026.12.08 (objects), the
header in the window, the position and the time, the end of the song, pause,
an error, the overlay (the MP3 code back after a module)."""
import random
import struct
import sys
import zlib

from mutagen.id3 import TIT2

from common import t, done, raw, tagged, row
from espsim import EspSim

WMF = open(sys.argv[1], "rb").read()
rnd = random.Random(7)


def body(n):
    return bytes(rnd.getrandbits(8) for _ in range(n))


def xm(size=9000, name=b"Stardust Memories", tracker=b"FastTracker v2.00", length=42, chn=16,
       pat=30, ins=31):
    h = b"Extended Module: " + name.ljust(20, b" ") + b"\x1a" + tracker.ljust(20, b" ") + \
        struct.pack("<HIHHHHHHHH", 0x104, 276, length, 0, chn, pat, ins, 1, 6, 125)
    return h + body(size - len(h))


def s3m(size=7000, name=b"Second Reality", cwt=0x1320, chans=(0, 1, 2, 3, 8, 9, 10, 11)):
    h = bytearray(name.ljust(28, b"\0") + b"\x1a\x10\0\0")
    h += struct.pack("<HHHHHH", 50, 20, 12, 0, cwt, 2) + b"SCRM" + bytes(16)
    ch = bytes(chans) + b"\xff" * (32 - len(chans))
    h += ch
    return bytes(h) + body(size - len(h))


def mod(size=6000, name=b"Space Debris", sig=b"M.K.", orders=(0, 1, 2, 5, 3), length=5):
    if sig is None:                                 # the old 15-sample format
        h = name.ljust(20, b"\0") + bytes(15 * 30) + bytes([length, 127]) + \
            bytes(orders).ljust(128, b"\0")
    else:
        h = name.ljust(20, b"\0") + bytes(31 * 30) + bytes([length, 127]) + \
            bytes(orders).ljust(128, b"\0") + sig
    return h + body(size - len(h))


def sim(data, name, **kw):
    a = dict(name=name, vis=lambda f: ([90] * 16, 100, 100))
    a.update(kw)
    return EspSim(WMF, data, **a)


def win_row(s, label, snap):
    return row(s.snapshots[snap], label)


T20 = 44100 * 20                                    # 20 s: 1000 frames

# -- XM: the stream loader, the header, the end of the song, the next file
x = xm()
s = sim(x, b"star.xm", track_total=44100 * 3)
code = s.run(snap_at=(60,))
t("XM: the ESP built the file", s.modules == [x], [len(m) for m in s.modules])
t("XM: parts of 2048 by XM_STREAM_LOAD, in order", [p[:2] for p in s.tparts] ==
  [(0xAB, o) for o in range(0, len(x), 2048)], s.tparts)
t("XM: the last part padded to 4", s.tparts[-1][2] == (len(x) % 2048 + 3) & ~3, s.tparts[-1])
t("XM: one pass, then play", s.t_cmds.index(0xA6) < s.t_cmds.index(0xA1) and s.t_maxloop == 1)
t("XM: the end of the song -> next file", code == 2, code)
t("XM: stopped and freed at the exit", s.t_cmds[-2:] == [0xA2, 0xE4], [hex(c) for c in s.t_cmds[-4:]])
snap = s.snapshots[60]
t("XM: the file", "star.xm" in row(snap, "File:"), row(snap, "File:"))
t("XM: title from the header", "Stardust Memories" in row(snap, "Title:"), row(snap, "Title:"))
t("XM: the tracker", "FastTracker v2.00" in row(snap, "Tracker:"), row(snap, "Tracker:"))
r = row(snap, "Channels:")
t("XM: channels, instruments, patterns", "Channels: 16" in r and "Instruments: 31" in r and
  "Patterns: 30" in r, r)
r = row(snap, "module")
t("XM: the position line", r.split() [:2] == ["|", "XM"] and "Pos " in r and "/42" in r and
  "Pattern " in r and "Row " in r and "BPM 125/6" in r, r)
t("XM: the time and the length", "00:00" not in row(snap, "03") and ":" in row(snap, "00:03"),
  row(snap, "00:0"))
t("XM: Load 100%", "100%" in row(snap, "Load"), row(snap, "Load"))
t("XM: the spectrum asked", len(s.vis_polls) > 30, len(s.vis_polls))
t("XM: no audio stream started", 0x90 not in s.cmds, [hex(c) for c in s.cmds[:6]])

# -- the song measured for longer than one esp_wait after the last part
s = sim(xm(5000), b"long.xm", track_total=44100, measure_polls=150000)
code = s.run()
t("long measure: still loaded and played", code == 2 and len(s.modules) == 1 and 0xA1 in s.t_cmds,
  (code, s.t_cmds))

# -- S3M: Scream Tracker 3.20, 8 channels
x = s3m(30001)
s = sim(x, b"second.s3m", track_total=44100 * 2)
code = s.run(snap_at=(60,))
snap = s.snapshots[60]
offs = [p[1] for p in s.tparts]
t("S3M: S3M_STREAM_LOAD, the parts the ESP asks for, back too", s.modules == [x] and
  {p[0] for p in s.tparts} == {0xAD} and offs != sorted(offs), s.tparts)
t("S3M: a part cut at the end of the file, padded to 4",
  any(p[2] < 2048 and p[1] + p[2] >= len(x) for p in s.tparts), s.tparts)
t("S3M: no object", 0xE0 not in s.t_cmds and 0xA0 not in s.t_cmds, [hex(c) for c in s.t_cmds[:6]])
t("S3M: Load 100%", "100%" in row(snap, "Load"), row(snap, "Load"))
t("S3M: played to its end", code == 2 and 0xA1 in s.t_cmds, code)
s = sim(s3m(90), b"cut.s3m", track_fail=(0, 0x91))
code = s.run()
t("S3M: refused -> BREAK, the next file", code == 2 and 0xEF in s.t_cmds, (code, s.t_cmds))

x = s3m()
s = sim(x, b"second.s3m", track_total=44100 * 2, track_new=False)
code = s.run(snap_at=(40,))
snap = s.snapshots[40]
t("S3M, firmware 12.08: an object (MAKE, WRITE.., INIT), no S3M_STREAM_LOAD", s.modules == [x] and s.init_types == [12]
  and 0xAD not in s.t_cmds and len(x) > 2048, (s.init_types, [hex(c) for c in s.t_cmds[:6]]))
s = sim(x, b"second.s3m", track_total=44100, track_new=None)
code = s.run()
t("S3M: 0xAE not answered: an object, no 0xAD", code == 2 and s.modules == [x] and 0xAD not in s.t_cmds,
  (code, [hex(c) for c in s.t_cmds[:8]]))
t("S3M: title", "Second Reality" in row(snap, "Title:"), row(snap, "Title:"))
t("S3M: Scream Tracker 3.20", "Scream Tracker 3.20" in row(snap, "Tracker:"), row(snap, "Tracker:"))
r = row(snap, "Channels:")
t("S3M: 8 channels, 20 instruments, 12 patterns", "Channels: 8" in r and "Instruments: 20" in r and
  "Patterns: 12" in r, r)
t("S3M: Pos of 50", "/50" in row(snap, "module"), row(snap, "module"))
s = sim(s3m(cwt=0x3214), b"it.s3m", track_total=44100)
s.run(snap_at=(30,))
t("S3M: Impulse Tracker", "Impulse Tracker" in row(s.snapshots[30], "Tracker:"), row(s.snapshots[30], "Tracker:"))

# -- MOD: M.K., 8CHN, FLT8, 15 samples
for sig, chn, ins, trk in ((b"M.K.", 4, 31, "Amiga MOD, M.K."), (b"8CHN", 8, 31, "Amiga MOD, 8CHN"),
                           (b"FLT8", 8, 31, "Amiga MOD, FLT8"), (b"12CH", 12, 31, "Amiga MOD, 12CH"),
                           (None, 4, 15, "Amiga MOD, 15 samples")):
    x = mod(sig=sig)
    s = sim(x, b"debris.mod", track_total=44100)
    s.run(snap_at=(30,))
    snap = s.snapshots[30]
    r = row(snap, "Channels:")
    t("MOD %s: MOD_STREAM_LOAD, %d channels, %d instruments, 6 patterns" % (sig, chn, ins),
      s.modules == [x] and {p[0] for p in s.tparts} == {0xAC} and
      ("Channels: %d " % chn) in r and ("Instruments: %d " % ins) in r and "Patterns: 6" in r, r)
    t("MOD %s: the tracker line" % sig, trk in row(snap, "Tracker:"), row(snap, "Tracker:"))
t("MOD: Pos of 5", "/5 " in row(snap, "module"), row(snap, "module"))

# -- XMZ: the stream loader of 2026.12.15; unpacked and measured for seconds after the last part
x = xm(12000)
z = struct.pack("<I", len(x)) + zlib.compress(x)
s = sim(z, b"star.xmz", track_total=44100, measure_polls=900000)
code = s.run()
t("XMZ: XMZ_STREAM_LOAD, parts in order", [p[:2] for p in s.tparts] ==
  [(0xAE, o) for o in range(0, len(z), 2048)], s.tparts)
t("XMZ: the module is the unpacked XM, no object", s.modules == [x] and 0xE0 not in s.t_cmds,
  [hex(v) for v in s.t_cmds[:6]])
t("XMZ: played, next file at the end", code == 2 and 0xA1 in s.t_cmds, code)
s = sim(z, b"big.xmz", track_fail=(0, 0x99))
code = s.run(snap_at=(20,))
t("XMZ: too big said so", "Too big for ESP32" in s.snapshots[20] and code == 2, code)

# -- XMZ on the firmware of 2026.12.08: an object, UNZIP, TRACK_INIT
s = sim(z, b"star.xmz", track_total=44100, measure_polls=150000, track_new=False)
code = s.run(snap_at=(30,))
c = [hex(v) for v in s.t_cmds]
t("XMZ, firmware 12.08: MAKE, WRITE.., UNZIP, INIT, PARAMS, PLAY", [v for v in s.t_cmds if v not in (0xA8,)][:3] ==
  [0xA2, 0xE4, 0xAE] and s.t_cmds.index(0xE0) < s.t_cmds.index(0xF2) < s.t_cmds.index(0xA0) < s.t_cmds.index(0xA1), c)
t("XMZ, firmware 12.08: the module is the unpacked XM", s.modules == [x], [len(m) for m in s.modules])
t("XMZ, firmware 12.08: next file at the end", code == 2, code)
t("XMZ: no header shown", "XM, packed (zlib)" in row(s.snapshots[30], "Tracker:") and
  "Channels: -" in row(s.snapshots[30], "Channels:"), row(s.snapshots[30], "Channels:"))

# -- pause: S stops the player, S again goes on; no end while paused
s = sim(xm(), b"star.xm", track_total=44100 * 4, keys={40: "s", 140: "s", 400: "esc"})
got = {}
s.on_frame = {f: (lambda f=f: got.__setitem__(f, s.t_samples)) for f in (60, 130)}
code = s.run(snap_at=(100,))
t("pause: the samples stand", got[60] == got[130], got)
t("pause: Paused shown", "Paused" in s.snapshots[100], row(s.snapshots[100], "Paused"))
t("pause: STOP, then PLAY again", s.t_cmds.count(0xA1) == 2, [hex(c) for c in s.t_cmds if c != 0xA8])
t("pause: the song ends later, next file", code == 2, code)

# -- Esc: out, stopped and freed
s = sim(xm(), b"star.xm", track_total=T20, keys={50: "esc"})
code = s.run()
t("Esc: back to WC", code == 0, code)
t("Esc: stopped and freed", s.t_cmds[-2:] == [0xA2, 0xE4] and not s.t_play)

# -- an error of the ESP at part 2: shown, the module dropped, next file
s = sim(xm(), b"bad.xm", track_fail=(2, 0x8F))
code = s.run(snap_at=(20,))
t("error: shown with its code", "ESP32 error #8F" in s.snapshots[20], row(s.snapshots[20], "error"))
t("error: BREAK sent", 0xEF in s.t_cmds, [hex(c) for c in s.t_cmds])
t("error: no PLAY", 0xA1 not in s.t_cmds)
t("error: the next file after it", code == 2 and s.frame >= 100, (code, s.frame))

# -- a module too big for the ESP (a 3.3 MB XM on the board): out of memory in words
s = sim(xm(), b"big.xm", track_fail=(2, 0x99))
code = s.run(snap_at=(20,))
t("out of memory: said so", "Too big for ESP32" in s.snapshots[20], row(s.snapshots[20], "error"))
t("out of memory: the next file", code == 2, code)

# -- the overlay: an MP3 after a module in the same memory, its tag read again
song = tagged(raw("cbr128.mp3")[:60000], [TIT2(encoding=1, text="After the module")])
s = sim(xm(), b"star.xm", track_total=44100)
t("overlay: module first", s.run() == 2)
s.start(song, name=b"song.mp3")
s.byte_rate = 16000
s.fmt_found = 2
f0 = s.frame
s.keys = {f0 + 60: "esc"}
code = s.run(snap_at=(f0 + 40,))
snap = s.snapshots[f0 + 40]
t("overlay: the MP3 tag after a module", "After the module" in row(snap, "Title:"), row(snap, "Title:"))
t("overlay: the MP3 played", code == 0 and s.start_fmts[-1:] == [2] and "MPEG-1 Layer III" in snap,
  (code, s.start_fmts, row(snap, "MPEG")))
s.start(xm(), name=b"star.xm")
t("overlay: a module again", s.run() == 2 and len(s.modules) == 2)

# -- a play list: an XM, then an MP3
files = {"m/a.xm": xm(4000), "m/b.mp3": tagged(raw("cbr128.mp3")[:40000], [TIT2(encoding=1, text="List MP3")])}
lst = b"a.xm\r\nb.mp3\r\n"
s = EspSim(WMF, lst, name=b"l.m3u", folder="m", files=files, track_total=44100, byte_rate=400000,
           fmt_found=2)
code = s.run()
t("list: the XM of the list played", s.modules == [files["m/a.xm"]], [len(m) for m in s.modules])
t("list: then the MP3", s.start_fmts == [2] and len(s.esp_streams) >= 1, s.start_fmts)
t("list: done -> next file", code == 2, code)

done()
