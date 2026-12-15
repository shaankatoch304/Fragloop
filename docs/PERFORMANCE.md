# Capture performance checklist

Small things to check when Fragloop capture stutters.

- Update the GPU driver before blaming the recorder.
- Close overlay apps (NVIDIA App, Discord, Xbox Game Bar) while capturing.
- Run one capture tool at a time; OBS and Fragloop share the hardware encoder.
- Keep the replay buffer on an SSD with free space.
- Capture at 75 fps unless you need more; it is the lightest encoder load.
- Lower the bitrate in Preferences when the encoder cannot keep up.
- Use the hardware encoder (NVENC, AMF, Quick Sync) instead of software HEVC.
- Shorten the replay buffer when the disk is the bottleneck.
- Disable animated wallpapers while gaming.
- Use the High performance power plan.
- Keep laptops plugged in for long sessions.
- Leave GPU headroom; a saturated card starves the encoder.
- Watch GPU memory in Task Manager; a full card stalls the encoder.
- Check %LOCALAPPDATA%\Fragloop\recorder.log after a stutter.
- Use borderless fullscreen and avoid switching display modes mid-session.
- Turn off Windows Game DVR to avoid a second capture hook.
- Keep the game's frame rate below the display refresh to reduce queueing.
- Test a short manual clip before recording a long session.
- Try the portable build when an issue looks machine-specific.
- Include the GPU model and recorder.log when reporting a stutter.
