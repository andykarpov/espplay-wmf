# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

Branches: `master` = the build for Wild Commander Improved 1.11i (FILEX READ_AT, versions `X.Y.Zi`;
the same sources as `source/plugins/espplay` of andykarpov/Wild-Commander-Improved
`feature/espplay`, only the include path of `src/CORE32_FILEX_API.ASM` (copied from WC Improved)
and the OUTPUT differ: keep them in step); `legacy` = the build for the stock WC 1.09..1.11 (WC file
stream, LOAD512 / GIPAGPL / LOADNONE, versions without `i`). A fix of the shared parts goes to both.

`ESPPLAY.WMF`: a Wild Commander plugin (plugin system #10, sjasmplus) for TS-Conf with ZiFi32
(ESP32-S3 on the SPI, ports #77 / #57). Modules (XM / XMZ / S3M / MOD) go to the tracker of the
Korochinskiy firmware (`src/tracker.asm`, the work of his XMPLAY.WMF; stream loaders 0xAB / 0xAC of
2026.12.08 for XM / MOD, 0xAD / 0xAE of 2026.12.15 for S3M / XMZ, as objects on an older one, `tracker.cpp`; object handles start at 0). It plays MP3 / WAV / Ogg / FLAC / AAC / M4A, play lists and radio on the audio stream player of
the ESP firmware (`ESP_CMD_AUDIO_*` 0x90..0x9B, tslabs/zx-evo#97 + #98, `pentevo/esp32/doc/esp32-audio.md`;
0x9A `AUDIO_URL_FILE` (PR #8) and 0x9B `AUDIO_GET_VIS` (PR #9) only in the Korochinskiy firmware;
our fork andykarpov/zx-evo, branch `karabas/esp32-audio` / `karabas/esp32-release`). The plugin only reads the file
and pushes it. It was made from the WC plugin of karabas-megabuzz (`firmware/src/wcplugin`,
MEGABUZZ.WMF): window, ID3 parser, MPEG scan, reader. The Megabuzz backend, clock probing, bass /
treble and the EMU build were taken out, so the two have diverged; fixes to the shared parts
(id3.asm, mpeg.asm, reader.asm, math.asm) may apply to both.

## Layout

- `src/main.asm`: header (extensions MP3 WAV OGG FLA: WC takes 3 letters of `.flac`), entry, main
  loop, keys, seek (offset = audio_start + t * alen / total_sec, then AUDIO_FLUSH with that offset),
  exit, variables (right after the code, not in the file; `vol` and `vis_on` are in the file, kept
  while WC keeps the plugin). Code and variables end near #B600 (1.3.0), BUF is at #B800: check the
  ASSERTs when adding.
- Two pages (header +34 = 2, blocks page 0 and page 1). `src/tracker.asm` is an overlay: assembled
  with `DISP ovl_start` into page 1, copied by `ovl_tk` (main.asm, MNGC_PL then LDIR with DI) over
  `ovl_start..ovl_end` = id3.asm + mpeg.asm, whose bytes are saved in page 1 at `P1_SAVE`; `ovl_mp3`
  puts them back at the start of every file (`play_file`, the entry: the play list code uses
  `read_text` of id3.asm). `ovl_cur` is in the file (a reload of the plugin brings the MP3 code).
  ASSERTs: `TK_SIZE <= OVL_SIZE`, `vars_end <= BUF` (page 0 is full: vars end at #B800 in 1.4.0i).
  Code in page 1 at #C000 never runs: WC gives #C000 back at every call.
- `src/esp.asm`: SPI primitives (WR_REGS / RD_REGS / WR_DATA / W_END), the player commands, the
  stream line of WAV / FLAC / Ogg, the diagnostic window. A PUSH is padded with zeros to a multiple
  of 4 bytes: the DMA of the ESP32-S3 takes words, an odd length stalled the stream on the board.
- `src/vis.asm`: the spectrum analyzer and the L / R meters (AUDIO_GET_VIS once a frame, the bar
  glyphs in chars 1..5 of the WC font: page 1 at #C000 through port #13AF, as VGMPLAY.WMF; given
  back in do_exit).
- `src/ui.asm`: the window (25 rows; drawn before the ESP takes the stream, filled again after); `src/id3.asm`, `src/mpeg.asm` (MP3 only); `src/reader.asm` (buffered
  FILEX READ_AT of the file of FENTRY, BUF 2 KB at #B800); `src/math.asm`; `src/wc*.asm` (WC API).
- `test/`: `wcsim.py` (WC), `espsim.py` (the ESP: a model of `audio_stream.cpp` and of the tracker
  commands of `tracker.cpp`; keep it in step with the firmware), `tags.py`, `player.py`, `playlist.py`, `vis.py`, `tracker.py`, `common.py`, `gen.py` (ffmpeg test files into
  test/work), `run.py` (all of them; `make test`).

## Rules

- `make test` (seconds) after every change; a behaviour of the firmware the plugin relies on gets a
  model in espsim.py and a test.
- The window is user-visible UI: a changed layout is shown to the user (the text of the model) first.
- Check on the board (Karabas Mini G, SD2, hwq ticket) before a release; ask before flashing the ESP.
- Release: version in `src/main.asm` (`DEFINE ESPPLAY_VERSION`; `legacy`: `DEFINE VERSION`), a section in CHANGELOG.md, tag `vX.Y.Z` (CI
  publishes ESPPLAY.WMF); then copy it to karabas-go `software/` by a PR.
