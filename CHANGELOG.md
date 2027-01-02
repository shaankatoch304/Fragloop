# Changelog

## 1.2.11 - 2027-01-02

- In-app updates no longer remove the app from the taskbar: the installer
  overwrites `Fragloop.exe` in place instead of deleting it first, and leaves
  the existing Start Menu shortcut and taskbar pin untouched on upgrades.

## 1.2.10 - 2027-01-02

- Replay buffer and manual recordings on NVIDIA no longer run a CPU colour
  conversion on every frame: NVENC takes the captured BGRA frames directly
  and converts them to 10-bit YUV on the GPU (about 1.4 to 0.4 CPU cores for
  a 75 fps 2560x1600 buffer in testing). Output stays Main 10 HEVC, now with
  explicit limited-range BT.709 tags.

## 1.2.9 - 2027-01-01

- Phone discovery no longer stops when a reply on the network has a malformed
  (non-text) name; the phone is still listed with a blank name.
- A recording saved as `.mkv` because the final rename failed is now
  auto-sent to the paired phone, matching the other save paths.
- The footer's phone status now updates immediately after pairing or
  forgetting a phone and no longer trusts corrupt saved pairing data.

## 1.2.8 - 2026-12-30

- Screenshots no longer fail with "capture failed" while the replay buffer or
  a recording is active: Fragloop now takes them through Windows GDI while it
  owns the display's Desktop Duplication session, and falls back to GDI when
  another app is duplicating the display.
- Starting a manual recording while the replay buffer is still filling no
  longer launches a second conflicting Desktop Duplication capture; it waits
  briefly for the buffer's first segment and reports if it is not ready yet.
- An unexpected error in the replay buffer supervisor now stops the capture
  threads and buffer cleanly with a log entry instead of silently leaving the
  buffer marked on with audio still recording.
- Fixed the Windows file version metadata in `version_info.txt` (was still
  1.2.6 while the product strings said 1.2.7).

## 1.2.7 - 2026-12-30

- Fix recording and the replay buffer failing immediately with ffmpeg exit
  code `-2` (shown as `4294967294`) on hybrid laptops whose display is driven
  by the integrated GPU: capture frames are now downloaded before NVENC, so
  NVENC no longer tries to open a session on the iGPU's display device.
- FFmpeg's actual error output is now written to `recorder.log` when the
  buffer or a manual recording exits early, instead of only the exit code.

## 1.2.6 - 2026-12-29

- The replay buffer no longer gives up for good after repeated ffmpeg
  failures (screen off/locked, fullscreen mode switches, GPU contention). It
  keeps retrying with a capped backoff and resumes on its own, so Alt+P saves
  the recent replay instead of restarting an empty buffer.

## 1.2.5 - 2026-12-28

- Windows shutdown and restart no longer stall on Fragloop's tray engine:
  pystray returned 0 for `WM_QUERYENDSESSION`, which Windows treats as a
  shutdown veto. The engine now allows the query and stops the replay buffer
  and any recording cleanly when Windows ends the session.

## 1.2.4 - 2026-12-26

- Quieter clip cards: removed the duplicate duration badge and repeated type
  from the meta line, softened the type pill and selection box, and show the
  delete button only on hover or keyboard focus.
- Taller 16:9 thumbnails (up to 150 px) with wider gaps between cards, so the
  library reads as a gallery instead of a dense wall of tiles.

## 1.2.3 - 2026-12-26

- Library is now a responsive thumbnail card grid (2-5 columns by window
  width) instead of full-width rows: type badge, duration and selection box
  sit on the thumbnail, with the filename, meta and delete button below.
- Header gains Library / Trim / Mobile navigation tabs, and the footer shows
  clip size with a storage bar plus phone pairing status.

## 1.2.2 - 2026-12-26

- Quieter, flatter desktop UI: the library window, clip cards, Preferences and
  dialogs now use solid charcoal surfaces, 1px borders, a single coral accent
  and plain text instead of translucent washes and gradients. Grain is off by
  default.
- The header shows the version beside the Fragloop name, the footer shows total
  clip size next to **Update now**, and Preferences uses a restrained selected
  rail with plain controls.

## 1.2.1 - 2026-12-26

- **Update now** is always visible in the footer. Clicking it checks GitHub
  Releases immediately: if a newer desktop build exists it starts the update;
  otherwise a small "You're up to date" window says there are no updates for
  now. If the check fails, the reason is shown instead of hiding the button.

## 1.2.0 - 2026-12-26

- In-app updates on Windows: Fragloop Studio checks GitHub Releases at launch
  and every six hours, ignoring mobile-only and pre-release tags. A newer
  desktop build shows **Update now** in the footer. One click shows a
  download/install window, downloads the installer over HTTPS,
  verifies it against the published SHA-256 checksum (API digest with
  `SHA256SUMS.txt` fallback), then closes Fragloop, installs silently in place,
  cleans up and relaunches the new version. Settings, phone pairing and clips
  are kept; a cancelled or failed download leaves the current app untouched.
- Updates and builds clean up after themselves: the installer removes the
  previous version's program files before copying the new ones, the update
  helper deletes the downloaded installer, stale `.old`/`.prev` binaries and
  old update downloads after a successful install, and `build_release.ps1`
  prunes older local desktop build artifacts after a new build succeeds.

## Mobile 1.3.0 - 2026-12-25

- Rebuilt the Fragloop Mobile UI around warm charcoal surfaces, cream ink and
  the brand coral accent, replacing the divider-heavy dark list with a
  connection card, a two-column clip grid, a segmented All / Videos /
  Screenshots control and quieter bottom-sheet and confirmation dialogs.
- Pairing now shows one short instruction, a grouped 6-digit code and a filled
  Copy code button; transfer progress lives inside the connection card.
- Same pairing, transfer protocol, Gallery storage and signing key as 1.2.0
  (versionCode 9), so sideloaded updates keep clips and settings.

## 1.1.0 - 2026-12-24

- Transfer progress: sending clips to the phone now opens a separate
  "Sending to phone" window with the phone name, current file (and "File x of
  y" for batches), bytes sent of the total, a progress bar and a large `xyz%`
  number. The percentage tracks the bytes actually written to the phone
  connection and covers multi-file sends as one total; the window closes when
  the transfer finishes and the usual sent / failed summary follows.
- Fragloop Mobile 1.2.0 shows the same real progress on the phone: while an
  upload is arriving, a "Receiving from PC" card appears under the connection
  status with the filename, transferred size, a progress track and `xyz%`,
  driven by the bytes the receiver writes to the Gallery. The foreground
  notification also shows `Receiving <file> - xyz%` with a progress bar. The
  card updates live, survives rotation, disappears on completion or error
  (the library refreshes as before), and the app keeps its protocol, pairing,
  single-copy storage and signing key (versionCode 8, Android 10+).
- `mobile.py` upload accepts an optional progress callback; the protocol is
  unchanged. Existing phones and PCs remain compatible.

## Mobile 1.1.0 - 2026-12-24

- Redesigned Fragloop Mobile with a quiet dark UI: flat surfaces and
  hairlines instead of cards, clear type hierarchy (brand + MOBILE header,
  status line with dot, "From your PC" library, underlined All / Videos /
  Screenshots tabs), flat file rows with thumbnail, title and meta, and a
  privacy footer. An empty library hides the summary and tabs.
- Pairing shows "Waiting for pairing", the 6-digit code in six tiles with
  Copy and a 3-step setup list; paired shows "Paired with <PC>" and a quiet
  Unpair action. Unpair and Delete use new confirmation dialogs (Delete is
  type-specific). The action sheet is top-rounded with a grabber, file
  header, monochrome icon rows (Open / Share / Delete) and centered Cancel.
  New launcher and action icons match the red ring brand mark.
- App updates is one quiet row: action hidden when up to date, tap to
  re-check, "Version x is available" / "Update" / "Retry" states, action
  hidden while checking or downloading (with progress track), and a
  downloaded APK is reused if install permission was denied.
- Robustness: handles configuration changes and keeps the library filter
  and pending-install state across recreation; preference updates redraw
  only the affected section; file rows expose a "More options"
  accessibility action and tabs use button semantics with selected state;
  footer paths no longer wrap mid-folder.
- Same protocol, single-copy Gallery storage, in-app updater and signing
  key as 1.0.5, so it upgrades in place. Built as
  `Fragloop-Mobile-1.1.0.apk` (versionCode 7). The Windows app is unchanged
  at 1.0.0.

## Mobile 1.0.5 - 2026-12-24

- Fixed the Android 11+ launch crash in 1.0.4 (`PhoneWindow.getInsetsController()`
  NullPointerException): the edge-to-edge window setup ran before
  `setContentView()`, so no decor view existed yet and tapping the app icon
  closed it immediately. Window setup now runs after the content view is
  installed and gets the insets controller from the decor view.
- Update check and download errors now include the actual reason in the toast
  (HTTP status / network error), and the garbled separators and symbols in the
  1.0.4 UI strings (`·`, `–`, `…`, `→`, `⋮`) are fixed.
- Same protocol, single-copy Gallery storage, in-app updater and signing key as
  1.0.4; pairing, settings and received clips are kept. Built as
  `Fragloop-Mobile-1.0.5.apk` (versionCode 6). The Windows app is unchanged at
  1.0.0. Phones on 1.0.4 must install 1.0.5 manually once because 1.0.4 cannot
  open to reach Update now; 1.0.3 and older can update in-app.

## Mobile 1.0.4 - 2026-12-24

- Redesigned Fragloop Mobile home screen: gradient connection card with
  PAIRED / SETUP status, six-tile pairing code with Copy code, numbered
  setup steps, and an Unpair button with confirmation; library totals
  (Clips, Videos, Screenshots) and a total-size badge; filter chips (All,
  Videos, Screenshots); file cards with rounded thumbnails, video play
  badge, Gallery folder label and circular overflow button.
- Redesigned file action sheet with a thumbnail header and icon action rows
  (Open, Share, Delete), plus custom confirmation dialogs for Delete and
  Unpair. The App updates card gets a state-colored button and a download
  progress bar.
- Vector icons, rounded ripples on every tappable surface, Android 11+
  edge-to-edge system bar insets, and a privacy footer. Same protocol,
  single-copy Gallery storage, in-app updater and signing key as 1.0.3, so
  it upgrades in place. Built as `Fragloop-Mobile-1.0.4.apk`
  (versionCode 5). The Windows app is unchanged at 1.0.0.

## 1.0.0 - 2026-12-23

- Phone export (Fragloop Mobile 1.0.3): pair an Android phone over local
  Wi-Fi with a 6-digit code, then send selected clips or screenshots to the
  phone's gallery from the row menu or the Send to phone button. The phone
  app lists every received file with a thumbnail, size and time, opens it
  in the gallery, and keeps a single stored copy (re-sending the same name
  replaces the older gallery entry). Holding a file (or tapping its ⋮
  button) opens actions to view, share via the Android share sheet (WhatsApp,
  Instagram, etc.) or delete it from both the list and the Gallery. An
  "Update now" card checks the GitHub releases for a newer mobile APK and
  installs it in place (keeping pairing and settings) after the one-time
  Android install-unknown-apps permission. A Mobile
  preferences page pairs or forgets the phone and toggles auto-send for new
  recordings, replays and screenshots. The recorder engine hands each saved
  file to a background sender so saving is never blocked; if the phone is
  offline the file stays on the PC. Transfers are authenticated with a
  per-pairing token, filenames are sanitized on the phone, and nothing leaves
  the local network.
- Engine reliability: restarting the replay buffer waits for a killed encoder
  and refuses to start duplicate capture threads while an old one is still
  alive. Stopping a recording survives a vanished video timestamp or a failed
  audio tail by saving the video, and buffer-backed saves report unexpected mux
  errors cleanly. A locked screenshot temp file no longer discards the capture.
- Studio reliability: trim errors are reported instead of silently ending the
  worker, open failures from replaced rows are ignored, preview players reap
  their ffmpeg child and close its pipe, and corrupt thumbnail frames from a
  zero-exit extraction are discarded instead of cached.

## 0.4.13 - 2026-12-21

- Fixed built-in Realtek speaker audio sync: buffer-backed replays and manual
  clips use the recalibrated timing, and direct recordings trim the startup
  audio offset plus Realtek's loopback lag before muxing. JBL settings stay
  unchanged.
- Capture and saves recover from blocked or missing folders and files: Studio
  and the engine start when capture folders are blocked, blocked folders are
  reported, replay and recording saves recreate their folders, and saves
  survive locked temp files, vanished segments or part files, and parallel
  replay starts. A stopped buffer no longer restarts during quit, and quitting
  waits for an in-flight screenshot.
- Studio keeps thumbnail and filmstrip cache problems from crashing lookups or
  saves, skips decoding cached filmstrips on the UI thread, and drops a preview
  frame replaced by a newer seek.
- Trim editor fixes: closed dialogs are released, Space activates focused
  buttons, handles no longer collapse at range edges, short clips can zoom
  past 400 pps, marking a split boundary keeps undo, and a vanished part file
  no longer breaks the save.

## 0.4.12 - 2026-12-19

- Audio capture recovers from more failures: manual loopback follows an output
  switch and reopens a stream that stays silent, a stalled microphone stream
  is reopened, and turning the microphone off after a stream error closes its
  PCM chunk instead of leaving it open.
- Saving a buffer clip survives a mux timeout and falls back to the video-only
  `.mkv`, a stopped encoder is waited for before muxing, and a failed recording
  start releases its audio claims and joins the capture threads it started.
- A screenshot rename retry no longer overwrites an earlier screenshot with
  the same timestamp.
- Studio keeps the windowed size when a maximized window is reopened, retries a
  failed clip duration probe instead of caching zero, flushes a pending bitrate
  change when Preferences closes, and keeps an open trim dialog alive when the
  library refreshes.

## 0.4.11 - 2026-12-18

- Saved replays no longer lose system audio after switching playback devices.
  The loopback capture now follows the current Windows default output, checks
  the endpoint's peak meter while no audio arrives, and automatically reopens
  a stream that stays silent while sound is actually playing. Manual
  recordings that reuse the buffer audio are fixed by the same change.

## 0.4.10 - 2026-12-18

- Dragging the window by its header now moves freely and smoothly: the drag
  hands off to the native Windows move loop instead of the app repositioning
  the window on every mouse move, and the window no longer snaps back when
  dragged or resized past a screen edge. A window whose header is unreachable
  is still pulled back on startup, and double-clicking the header still
  maximizes and restores.

## 0.4.9 - 2026-12-18

- Minimize now works while the app fills the screen, and a saved maximized
  window no longer reopens covering the taskbar or stuck in a full-screen
  state. Maximizing fills the work area without hiding the taskbar, restoring
  returns to the previous size, and restored windows can be resized again by
  dragging any edge or corner. `Win+Up` native maximize folds into the same
  mode instead of trapping the window.
- The close button is now a clear cross instead of a red dot that looked like
  a record indicator. Recording rows use a softer tint without the redundant
  icon badge, empty-library text is easier to read, the window border is a
  touch stronger, and the Preferences footer clears the bottom edge.
- Trimmed clips now use a constant frame rate at the source's frame rate.
  `-ss` with passthrough timing bunched frames into bursts on recordings with
  millisecond-rounded timestamps, making the video stutter against the audio.
- Capture now tops out at 75 fps instead of 120: still above 60 for smooth
  motion, without the duplicate frames and NVENC load of the higher cap.
  Software HEVC stays at 60 fps.
- Thumbnail and filmstrip caches now rebuild after a failed or corrupt save and
  clean up leftover partial files. Same-named captures in different folders no
  longer share a cache entry, and a clip that vanished between listing and
  loading no longer throws while its thumbnail is built.
- File sizes just below a unit boundary now round up to the next unit instead
  of showing "1024 KB" or "1024 MB".
- The clip row clock clamps negative positions and shows an hour field for
  clips longer than an hour.
- The trim dialog no longer says cuts land on a keyframe and are copied
  unchanged; it now says they are re-encoded for a frame-accurate cut.
- Very short clips now get a thumbnail, and a probe that returns `inf`, `NaN`
  or a negative length is treated as unknown instead of skewing a save.
- Select all stays hidden while every row is still saving, and pressing I or O
  at the opposite edge keeps the current range instead of collapsing it.
- A filmstrip frame that fails to extract keeps its slot, so later thumbnails
  no longer show the wrong moment.
- A blocked or missing Screenshots folder now reports the failure instead of
  ending the capture thread silently.
- A failed final rename no longer loses a replay or trim: the finished file is
  kept under a fallback name instead of being deleted.
- Quitting the recorder no longer deletes a trim that is still encoding.
- Clips with a timestamp Windows cannot format now show "Unknown date" instead
  of disappearing from the library.
- An infinite or non-finite trim time now shows `0:00` instead of crashing the
  dialog, replay lengths given as floats format correctly, and a zero-width
  preview asks for no frame height.
- A thumbnail that finished decoding is kept even when its cache file cannot be
  replaced, and a clip overwritten within the same second now rebuilds its
  thumbnail instead of reusing the stale one.
- A screenshot whose first target name is locked now saves under a fallback
  name instead of deleting the finished PNG, and a replay save no longer
  overwrites an older `.mkv` fallback with the same timestamp. A save also
  skips buffer segments that vanished mid-run, and a zero-length audio tail no
  longer writes the whole buffer into the clip.

## 0.4.8 - 2026-12-11

- The clip library now has a checkbox on every item. Tick the clips and
  screenshots you no longer need, then choose Delete selected to move them to
  the Recycle Bin together. Select all and Clear selection are one click, the
  delete is still confirmed, and files that are open in another app stay
  selected with a warning so you can retry.

## 0.4.7 - 2026-12-11

- Replay muxing now declares each ffmpeg run's real duration, so a restart or
  bitrate change no longer leaves a gap that shifts later audio out of sync.
  Restart audio cuts are sized from the actual files, so an encoder stall
  longer than five seconds is dropped completely instead of drifting.
- `Alt+P` during a direct recording no longer starts a second replay buffer;
  it asks you to stop the recording first.
- A screenshot that cannot delete its temp file still reports the failure, and
  two `Alt+F` presses in the same second no longer fight over one temp name.
- Turning the microphone off and on again no longer mixes audio from before the
  re-enable into the next replay or clip save.
- Manual clips hold the buffer's save lock while they read segments, so a
  buffer restart cannot delete the files out from under a save.
- Deleting a clip too large for the Recycle Bin now warns before permanent
  deletion, and cancelling that warning counts as a failed delete.
- Crashed saves clean up after themselves: hidden `.part` files are removed
  after 30 minutes, raw `.video.mkv` files left by a crashed recording are
  pruned, and cached thumbnails for deleted clips no longer accumulate.
- If the final recording rename fails because another app holds the target, the
  clip is kept as `.mkv` instead of being lost.
- Replays whose name had to take a collision suffix (`_replay_2.mp4`) are now
  tagged as replays in the library.
- Trims now start exactly on the chosen frame. The old stream copy could only
  begin on a keyframe and hid the pre-roll behind an edit list, which some
  players (VLC) ignored, showing up to two seconds before the in point. The
  selected range is re-encoded at the source bitrate so video and audio stay
  in sync everywhere.

## 0.4.6 - 2026-12-09

- Capture now runs at up to 120 fps on a 120 Hz or faster display, so a game
  running above 60 fps keeps its motion instead of being cut to 60. A 60 Hz
  display still records 60, and the software HEVC fallback stays at 60. 120 is
  twice 60, so a 60 fps game only adds duplicate frames that halve cleanly and
  compress to almost nothing; at the same bitrate, clip size is unchanged.

## 0.4.5 - 2026-12-09

- Drag a screenshot or clip straight out of the library into WhatsApp, Mail,
  Explorer or any other app that accepts files. It shares the original file,
  so nothing is copied and a stopped save cannot be dragged.
- Capture is capped at 60 fps. A 30-60 fps game recorded at 240 fps was mostly
  duplicate frames, and players dropped them unevenly, which looked choppy;
  the cap keeps clips smooth and much smaller.

## 0.4.4 - 2026-12-07

- Clip rows now work from the keyboard: Tab reaches a row, Enter or Space
  opens it, Delete removes it (with the usual confirmation), and a focus ring
  shows the selection. Screen readers get names for the titlebar, Preferences,
  folder and trim controls. Older clips show their date, the empty library
  lists the capture hotkeys, F5 rescans, the context menu can copy a clip's
  path, and a failed delete explains why instead of failing silently.
- The uninstaller now stops the app, removes its program files, app data,
  settings, autostart and shortcuts, and optionally deletes
  `Videos\Fragloop`. The portable build includes `Uninstall.bat`, which removes
  only Fragloop's own files. `Videos\Captures` is left alone because Xbox Game
  Bar shares it.
- ffmpeg and ffprobe now accept only local file input, discard probe stderr
  and time out a trim that stalls, so a crafted clip cannot hang the window or
  feed an endless error log into memory.
- Frame decoding is capped at 2160 px tall (and cached stills are size
  checked), so a clip with a crafted extreme aspect ratio cannot exhaust
  memory when the library, a filmstrip or the trim preview opens it.
- Pillow was updated from 12.3.0 to 13.0.0, clearing the advisories published
  against 12.3.0.
- "Open file location" passes the path as a separate Explorer argument instead
  of building a command line, so a filename can never add Explorer switches.
- `Alt+P` now restarts the replay buffer when it was off instead of only
  reporting that it is off. That covers a buffer that stopped after sleep, a
  GPU/encoder reset or an accidental tray toggle; press it again once the
  buffer has filled.
- The trim editor now mirrors Filmora's dark timeline: a flat timecode ruler, a
  filmstrip video track, a blue audio lane, white edge handles and an orange
  playhead. The clip is drawn only inside the kept range, so trimmed-away
  footage reads as empty track. Undo, redo, delete and split sit in a toolbar
  above the track, with the zoom slider (or Ctrl+wheel) for frame precision and
  Fit at its right. Dragging an edge shows Start/End and Length live, keeps the
  edge under the cursor even when the timeline scrolls, and the preview follows
  it.
- Split at the playhead, click the dimmed part to keep that side, or press
  Delete to drop it. Undo and redo (Ctrl+Z / Ctrl+Shift+Z) cover trims, splits,
  deletes and restored edges. Add clip (A) queues the current range, so one
  source can produce several clips in a single session; Trim saves every queued
  range as its own stream copy, with quality untouched.
- Filmstrips are built in the background as clips appear in the library, so
  Trim opens with its timeline and preview already loaded.
- Thumbnails and clip durations are built off the UI thread, so opening a
  large library no longer freezes the window.
- A replay save still includes audio when ffprobe cannot report the concat
  duration.
- A replay buffer that gives up after repeated ffmpeg failures now stops its
  audio capture threads instead of leaving them writing forever.
- Quitting waits for an in-progress replay save and removes leftover
  `.part.mp4` files.
- The tray's "Open Fragloop folder" action works again.
- Changing the bitrate applies once after the slider settles; the brief buffer
  restart gap is cut from replay audio so sound stays in sync.
- A replay saved right after the buffer restarted no longer fails on the empty
  segment that restart leaves behind.
- Manual recordings longer than the buffer's ~1 h audio window no longer start
  with silence: the audio chunks a clip needs are kept until it is saved.
- A manual clip's audio stays in sync when ffmpeg takes seconds to close a long
  file; the tail is anchored to the first frame plus the clip duration instead
  of the file's close time.
- Manual recordings no longer start a second 240 fps 10-bit HEVC encoder while
  the replay buffer is on. The clip is cut from the buffer's own segments, so
  the game and the clip stay smooth; the segments it needs are kept until the
  clip is saved.
- Fragloop now runs on AMD and Intel GPUs: it picks the first working encoder
  from `hevc_nvenc`, `hevc_amf`, `hevc_qsv`, then software `libx265`, keeping
  10-bit HEVC and the configured bitrate on every path. Software HEVC is capped
  at 60 fps to stay real-time.

## 0.4.3 - 2026-11-27

- Preferences pages now use the same near-black background as the main
  window instead of the lighter default scroll-area panel color.
- Right-click a clip to open its folder in File Explorer with the file
  selected.
- Screenshots, replay saves and manual recordings now go to separate
  `Screenshots`, `Replay Buffer` and `Recordings` folders under
  `Videos\Fragloop` instead of one shared `Captures` folder. Older clips stay
  in `Captures` and remain in the library.
- The clip context menu now has Play and Delete, and Open file location is
  disabled while a clip is still saving.
- Escape closes Preferences, and the window keeps the position you move it to.
- A folder that cannot be opened shows a message instead of failing silently.
- Manual recordings refuse to start when the drive has less than 2 GB free,
  and two recordings started in the same second no longer overwrite each
  other.
- The recorder log rotates at 1 MB, and the tray menu can open it directly.
- The library refresh survives a clip disappearing between scans, and empty
  files show 0 KB instead of 1 KB.
- Clip hover and double-click animations are smoother: eased fades, a soft
  press pulse, and no hover flicker when the pointer moves onto the delete
  button.
- Manual recordings and the replay buffer now follow the primary display's
  current refresh rate instead of a fixed 120 fps.
- Preferences has a 20-200 Mbps video bitrate slider with estimated one-minute
  and buffer sizes; the buffer restarts automatically to apply a new value.

## 0.4.2 - 2026-11-26

- Preferences controls use neutral dark colors instead of the red recording
  accent, so checkboxes, the slider, the close button and the focused input
  no longer stand out in red.

## 0.4.1 - 2026-11-26

- Preferences is taller and each page scrolls, so the Microphone input is
  fully visible instead of being clipped at the bottom edge.

## 0.4.0 - 2026-11-26

- Optional microphone: choose Off, System default or a specific input in
  Preferences → Recording → Microphone, or toggle it from the tray. The mic is
  mixed with system audio in replay saves and manual recordings.
- Audio mixing is limited to keep peaks clean, and the mic follows device
  changes without restarting the replay buffer.

## 0.3.0 - 2026-11-26

- Preferences opens with Ctrl+, and double-clicking the title bar
  maximizes or restores the window.
- Slider handles and focused controls show clearer hover and focus states.
- Rounded surfaces got a softer, roomier look: the window and Preferences
  panels use 18 px corners, clip cards 16 px, and controls and menus 7-10 px,
  with more breathing room around the header and clip list.
- Window controls are larger, and Close is now a red record dot instead of
  an X, matching the app mark.
- `Alt+F` saves a PNG screenshot of the display to `Videos\Captures`.
- Screenshots appear in the main library with a warm glass card and a camera
  badge, so they read differently from clips.
- New screenshots show up in the library immediately after capture; the
  single-frame grab now finishes in about a quarter second instead of two.
- Replay saves use a violet glass card with a replay-arrow badge, and manual
  recordings use a red glass card with a record dot; every clip row also names
  its type beside the badge.
- Saved replays and manual recordings are muxed to a `.part` name and renamed
  into place when complete, so they appear in the library at once instead of
  after the old two-second guard.
- Clip rows animate on hover and press, and double-clicking starts the player
  off the UI thread, so the window stays responsive and reacts immediately.
- The main window no longer shows hotkey hints; they stay in Preferences.
- Media in `Videos\Captures` is treated as untrusted: preview thumbnails
  reject oversized or malformed images, and ffmpeg/ffprobe probes time out
  instead of freezing the window or holding the recorder busy forever.
- Replay saves quote buffer paths before handing them to ffmpeg's concat
  demuxer, so an apostrophe in the profile path cannot inject directives.
- Clip names, folder paths and dialogs render as plain text, so a filename
  cannot inject markup into the interface.
- Saving a replay or stopping a recording now shows a "Saving…" row in the
  library immediately, then swaps in the finished clip and thumbnail.
- Replay saves no longer overwrite an existing clip when two saves share a
  timestamp; the buffer also releases its ffmpeg log handle after launch.

## 0.2.0 - 2026-11-22

- Alt+G start/stop runs off the hotkey thread now: a slow stop no longer
  swallows or queues presses. Repeat presses while busy are ignored instead of
  replaying as a burst of start/stop toggles.
- Studio is now a frameless, translucent window: the desktop shows through the
  dark panel, with custom minimize, maximize and close controls and edge
  resizing.
- A gear in the header opens a preferences window with a section rail:
  general window behavior and hotkeys, appearance (panel opacity and grain),
  clip sorting and delete confirmation, storage folders and free space, and
  an About page. The old Open folder button moved there.
- The replay buffer length is now a Preferences slider from 1 to 15 minutes
  with second-level precision (5 minutes by default). The engine picks up the
  change without a restart.
- Studio shows the clip count with total size, a persistent hotkey hint, and
  remembers its window size and position. Clip sizes switch from MB to GB
  above 1024 MB.
- Studio no longer re-probes clip durations on every refresh or rebuilds a
  thumbnail for a clip that is still being muxed.

## 0.1.1 - 2026-11-22

- Encode 10-bit HEVC at an 80 Mbit/s average with 110 Mbit/s peaks: a
  7-minute clip now stays under 5 GB instead of ~10 GB. Existing H.264 clips
  are unaffected.
- Retune the audio close-time anchors for HEVC: replay saves now land within a
  few milliseconds of the video and buffer-backed manual clips within ~30 ms.
- Rotate the buffer's PCM audio during silent stretches too, so one silent
  file cannot grow for hours and inflate the buffer folder.
- Show the app version in the bottom-right corner of the window.
- Prevent duplicate app windows when the exe is opened twice.

## 0.1.0 - 2026-11-20

- Initial public release.
- Windows installer and portable zip.
- GPU-direct capture (`ddagrab` -> `h264_nvenc`), constant 120 fps.
- Five-minute replay buffer with hotkey save.
- WASAPI loopback audio that follows the Windows default output device.
- Native clip library window and tray menu.
