# Fragloop

[![checks](https://github.com/shaankatoch304/Fragloop/actions/workflows/checks.yml/badge.svg)](https://github.com/shaankatoch304/Fragloop/actions/workflows/checks.yml)

GPU-direct game clip recorder for Windows, with a replay buffer you can set
from 1 to 15 minutes. Developed by [Shaan Katoch](https://github.com/shaankatoch304).

**Status: beta.** NVIDIA and Intel paths are hardware-tested; AMD support is
implemented but not verified on an AMD machine.

![Fragloop Studio](docs/screenshot.png)

Fragloop records at up to 75 fps straight from the GPU and keeps
a rolling buffer (5 minutes by default, up to 15). Press `Alt+P` and the buffer
is saved as an MP4 — no need to have been recording. `Alt+G` records manually,
and `Alt+F` saves a PNG screenshot.

## Download

Prebuilt Windows builds are on the [Releases](https://github.com/shaankatoch304/Fragloop/releases) page.

- **Setup (recommended)** - `Fragloop-1.2.10-win64-setup.exe`: per-user install,
  Start menu shortcut, optional autostart.
- **Portable** - `Fragloop-1.2.10-win64-portable.zip`: extract anywhere and run
  `Fragloop.exe`.
- **Checksums** — `SHA256SUMS.txt` lists the hashes of both builds.

**In-app updates:** **Update now** sits in the footer at all times. Fragloop
Studio also checks GitHub Releases at launch and every six hours. Clicking
**Update now** checks immediately: if a newer desktop build is out, a window
shows progress while it downloads the installer over HTTPS, checks its SHA-256,
closes Fragloop, installs over the previous version, removes the old version's
files and restarts. Otherwise it says you're up to date. Clips, settings and
phone pairing are kept.

The builds are unsigned, so SmartScreen may show "Windows protected your PC".
Choose **More info → Run anyway**.

## Uninstall

Run the setup's uninstaller (Settings → Apps → Installed apps → Fragloop). It
stops the app, removes the program files, app data, settings, autostart and
shortcuts, and asks whether to delete `Videos\Fragloop`. Clips in
`Videos\Captures` are left alone because Xbox Game Bar uses that folder too.

The portable build includes `Uninstall.bat` in the Fragloop folder. It removes
only Fragloop's own files, so a shared extraction folder is safe. For a silent
cleanup:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File uninstall.ps1 -Yes -KeepRecordings
```

Add `-RemoveRecordings` to delete the videos too, or `-DryRun` to preview the
cleanup.

## Features

- **Runs on any Windows GPU** — Desktop Duplication (`ddagrab`) feeds NVENC on
  NVIDIA, AMF on AMD, or Quick Sync on Intel, all encoding 10-bit HEVC. On a
  PC without a GPU encoder it falls back to software HEVC.
- **Smooth CFR capture** — manual clips and the replay buffer record at a
  constant 75 fps, or the display's current rate when that is lower. CFR output
  avoids the judder VFR capture produces in players.
- **Configurable replay buffer** — 1 to 15 minutes with second-level precision
  (5 minutes by default), two-second segments, saved in seconds.
- **Bitrate slider** — set video quality from 20 to 200 Mbps in Preferences.
  The window shows the estimated one-minute size for both the replay buffer and
  manual clips, plus the total for the current buffer length.
- **System audio and optional mic** — WASAPI loopback switches automatically
  when you change the Windows default output device. Pick a microphone in
  Preferences to mix it into every replay and recording; system audio is
  always included.
- **Screenshots** — `Alt+F` saves a PNG of the display to
  `Videos\Fragloop\Screenshots`.
- **Organized captures** - replay saves and manual recordings also get their
  own folders under `Videos\Fragloop`, so each capture type stays together.
- **Themed clip cards** — screenshots get a warm card with a camera badge,
  replay saves a violet card with a replay arrow, and manual recordings a red
  card with a record dot; each row names its type beside the badge.
- **Instant save feedback** — a replay save or a recording stop appears in the
  library immediately as a "Saving…" row, then becomes the finished clip.
- **Drag to share** — drag a screenshot or clip from the library into WhatsApp,
  Mail, Explorer or any other app that accepts files; the original file is
  shared, not a copy.
- **Multi-select delete** — tick items in the library, or use Select all, and
  choose Delete selected to move them to the Recycle Bin together. A failed
  item stays selected with a warning so you can retry.
- **Send to phone** — pair the Fragloop Mobile app on Android once, then
  right-click any clip or select several and click Send to phone. A separate
  progress window shows the file, size and percentage while it uploads, and the
  phone app shows its own receiving percentage. With auto-send on, every new
  recording, replay and screenshot goes to your phone's gallery over the local
  Wi-Fi, with no cloud and no account. See
  [Phone export](#phone-export-fragloop-mobile).
- **Filmora-style trimming and splitting** - right-click a clip and choose Trim
  for a dark filmstrip timeline that mirrors Filmora: a flat timecode ruler, a
  blue audio lane, white edge handles, an orange playhead, and undo / redo /
  delete / split plus the zoom slider in a toolbar above the track. Drag either
  edge of the clip to trim, drag it back out to restore, and the preview
  follows the edge with a live Start/End + Length readout; press I / O to mark
  the playhead, with no typing. Play previews only the selection. Split at the
  playhead, then click the dimmed part to keep that side or press Delete to
  drop it; Ctrl+Z undoes and Ctrl+Shift+Z redoes. Add clip (A) queues the
  current range, so one source can become several clips in a single session.
  Filmstrips are built in the background when clips appear, so the editor opens
  ready. Each range is re-encoded at the source bitrate, so the cut starts
  exactly on the chosen frame instead of the previous keyframe.
- **In-app updates** — **Update now** in the footer checks GitHub Releases
  immediately; when a newer desktop build is available it downloads, verifies
  and installs it in place, cleans up the previous version's files and restarts
  Fragloop without touching clips, settings or phone pairing. When already
  current it shows that there are no updates for now.
- **Native window and tray** — a frameless, translucent clip library with
  thumbnails, clip count and total size, a preferences window for appearance,
  recording, clips and storage, and hotkeys that work while a game has focus.
  The library follows the capture folders automatically; press F5 to scan
  again. Tab reaches a clip, Enter or Space opens it, Delete removes the
  focused clip, and the checkboxes delete several at once.
- **MP4 (10-bit HEVC + AAC)** — roughly half the H.264 size at the same
  quality. Windows needs the free HEVC Video Extension (or VLC/MPC) to play it.

## Trim editor

![Fragloop trim editor](docs/trim.png)

## Phone export (Fragloop Mobile)

Fragloop Studio can send clips and screenshots straight to an Android phone
on the same Wi-Fi. Transfers use UDP discovery (port 47825) and HTTP upload
(port 47826) on your local network only; nothing is uploaded to the cloud.

1. On the phone, install `Fragloop-Mobile-1.3.0.apk` from the releases page
   (allow "Install unknown apps" once) and open it. While unpaired it shows
   "Waiting for pairing" with a 6-digit code and a Copy code button; once
   paired it shows "Paired with <PC>" and a quiet Unpair action.
2. On the PC, open Fragloop Studio → Settings → Mobile → **Pair phone…**.
   Pick the phone in the list (or type its address) and enter the code.
3. Right-click a clip → **Send to phone**, or tick several clips and click
   **Send to phone (N)** in the toolbar. A separate progress window shows the
   current file, bytes sent and percentage, and the phone shows a "Receiving
   from PC" card with the same 0-100% progress while it writes the file.
   Videos land in `Movies/Fragloop`, screenshots in `Pictures/Fragloop`.
   The **Clips** library summarises
   the list (clips, videos, screenshots and total size), filters with a
   segmented All / Videos / Screenshots control and lays files out as a
   two-column thumbnail grid with name, type, size and time (nothing is stored
   twice). Tap a file to open it, or hold it (or tap its ⋮ button) for the
   action sheet:
   Open, Share to WhatsApp, Instagram and other apps through Android's share
   sheet, or Delete from the phone and Gallery after a confirmation. The
   **App updates** row checks the latest GitHub release for a newer
   `Fragloop-Mobile-*.apk` asset, downloads it over HTTPS with progress and
   hands it to Android's installer (allow "Install unknown apps" for
   Fragloop Mobile once; sideloaded builds keep the same signing key so
   updates keep pairing and settings).
4. For hands-off sending, tick *Send new recordings, replays and screenshots
   to my phone*. The recorder engine sends each new file in the background;
   if the phone is off or away from Wi-Fi the file stays on the PC.

If the phone is not found, check that both devices are on the same Wi-Fi
network (guest networks often block device-to-device traffic) and allow
Fragloop Mobile through Windows Firewall if prompted. Only one phone can be
paired at a time; use **Forget phone** in Preferences or **Unpair** in the
app to change devices.

## Requirements

- Windows 10/11, 64-bit
- A GPU encoder is recommended: NVIDIA NVENC (Turing or newer), AMD AMF, or
  Intel Quick Sync. Without one, Fragloop falls back to software HEVC at 60 fps.
- Release builds include ffmpeg. Source builds need ffmpeg 7 or newer
  (`ffmpeg.exe` and `ffprobe.exe`) next to `Fragloop.exe`
- Free disk space: at the default 80 Mbps, allow about 0.6 GB per minute — the
  five-minute buffer needs roughly 3 GB (9 GB at 15 minutes). Saving needs room
  for the temporary concat as well (~2x briefly). A higher bitrate scales both
  numbers up; the Preferences window shows the estimate for the current value.

Tested on Windows 11, RTX 5070 Ti Laptop GPU, 2560x1600 @ 240 Hz. The Intel
Quick Sync and software HEVC paths were live-tested on the same machine; AMD
AMF needs a machine with an AMD GPU.

## Hotkeys

| Shortcut | Action |
| --- | --- |
| `Alt+G` / `Ctrl+Alt+G` | Start / stop a manual recording |
| `Alt+P` / `Ctrl+Alt+P` | Save the replay buffer (last 1–15 minutes) |
| `Alt+F` / `Ctrl+Alt+F` | Save a PNG screenshot |

Clips are written to `Videos\Fragloop`, split into `Screenshots`,
`Replay Buffer` and `Recordings`. Older clips in `Videos\Captures` still show
in the library. The replay length (1–15 minutes) and video bitrate
(20–200 Mbps) are set in Preferences. `RECORD_FPS` (75), `VIDEO_BITRATE` and
`SEGMENT_SECONDS` at the top of `recorder.py` are fallbacks/defaults; capture
is capped at `RECORD_FPS`, or the display rate when that is lower. Software
HEVC is capped at 60 fps.

## How it works

1. `ddagrab` captures the display on the GPU and duplicates frames to a
   constant 75 fps, or the display's current rate when that is lower.
2. The first working encoder (`hevc_nvenc`, `hevc_amf`, `hevc_qsv`, then
   software `libx265`) encodes 10-bit HEVC at the Preferences bitrate (80 Mbit/s
   average and 110 Mbit/s peaks by default) into two-second Matroska segments
   tagged with forced IDR frames, so the replay buffer can be concatenated
   without re-encoding. NVENC converts the captured BGRA frames to 10-bit YUV
   on the GPU, avoiding a CPU conversion pass on every frame.
3. WASAPI loopback writes 48 kHz stereo PCM into rotating five-minute chunks,
   padded against the wall clock so silence does not shift the timeline.
4. A replay save concatenates the newest segments for the chosen length, trims
   the matching audio tail (minus any bitrate-restart gap), and remuxes video
   (copy) plus AAC audio into an MP4. A manual recording with the buffer on
   reuses the same segments from the moment it started, so only one encoder
   runs.
5. The engine runs as a tray process; `Fragloop.exe` opens the window and starts
   the engine as a child process, so a window crash cannot stop a recording.

## Build from source

Python 3.12 is what the build and CI checks use.

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pip install -r requirements-dev.txt

# Put ffmpeg.exe and ffprobe.exe in the project root first.
python -m PyInstaller --noconfirm Fragloop.spec
Copy-Item ffmpeg.exe,ffprobe.exe dist\Fragloop\
```

The build lands in `dist\Fragloop`. Run it from there; the app expects
`ffmpeg.exe` and `ffprobe.exe` beside the executable.

Build the installer and portable zip (needs Inno Setup 6):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_release.ps1
```

Both release files are written to `release\`.

Run from source instead:

```powershell
pythonw app.py        # window + engine
python recorder.py    # engine only (tray, hotkeys, capture)
```

Development checks:

- `python selftest.py` — record four seconds and verify video + audio.
- `python buftest.py` — small replay-buffer save and container check.
- `python studiotest.py` — clip rows, saving state, media caps, library
  filtering and audio mixing.
- `python hotkeytest.py` — hotkey toggle guard, no capture needed.
- `python sendkey.py 47` — synthetic `Alt+G` (hex virtual-key code).

## Troubleshooting

**No audio in a clip.** The recorder captures the Windows *default* output
device. If the game selects a different device in its own settings, or uses
WASAPI exclusive mode, loopback will not hear it. Everything else is captured,
including Bluetooth headphones.

**The microphone is silent.** Open Preferences (`Ctrl+,`) and pick the input
under Recording → Microphone. Allow microphone access for desktop apps in
Windows Settings → Privacy → Microphone, and check the input level in Windows
Sound settings. The tray menu also has a Microphone on/off toggle. System
audio is recorded whether the mic is on or off.

**Hotkeys do nothing.** Another application owns `Alt+G`/`Alt+P`/`Alt+F`.
Close it or change `HOTKEY_VK` in `recorder.py`.

**The buffer stopped by itself.** Press `Alt+P` and it will try to start again
(press it a second time once the buffer has filled). If it stops again, check
`%LOCALAPPDATA%\Fragloop\recorder.log`. The usual causes are low disk space, a
missing/broken ffmpeg, or another process holding an NVENC session.

**No video encoder.** Fragloop tries `hevc_nvenc`, `hevc_amf`, `hevc_qsv`,
then software `libx265`. Update the GPU driver if the log reports that every
hardware encoder failed, and expect a lower frame rate on the software path.

## Project layout

```text
app.py            entry point; window mode spawns the engine
recorder.py       engine: hotkeys, buffer, GPU capture, audio, saves
studio.py         PySide6 clip library window
mobile.py         phone export: discovery, pairing, uploads, settings
android/          Fragloop Mobile app source (Java, built without Gradle)
Fragloop.spec     PyInstaller build definition
version_info.txt  Windows version resource for Fragloop.exe
installer/        Inno Setup script
scripts/          release build script and Android APK build script
icon.ico          application icon
docs/             README screenshots
selftest.py       headless recording smoke test
buftest.py        headless buffer smoke test
studiotest.py     headless Studio row and library checks
mobiletest.py     headless phone export checks (fake phone on loopback)
hotkeytest.py     hotkey toggle guard (no capture)
sendkey.py        synthetic hotkey helper
```

## Security

Fragloop reads untrusted media and writes local captures. To report a
vulnerability, use the private channel in [SECURITY.md](SECURITY.md) rather
than a public issue.

## License

Source is available to read; all rights reserved. Copyright (c) 2026 Shaan
Katoch. Compiled builds may be shared free of charge for personal use. See
[LICENSE](LICENSE).

ffmpeg is not included in this repository. Bundled builds ship FFmpeg under
GPLv3; see [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt). If you
redistribute a build, follow the license of the ffmpeg binaries you ship.
Fragloop is not affiliated with NVIDIA.
