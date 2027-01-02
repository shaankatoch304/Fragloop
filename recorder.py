"""Fragloop - tiny tray recorder.

Alt+G starts/stops. Records the primary display at up to 75 fps with NVENC
straight from the GPU and system audio via WASAPI loopback,
optionally mixed with a microphone chosen in Preferences. Alt+P saves the last
1-15 minutes (5 by default) from the replay buffer. Alt+F saves a PNG
screenshot.
Files land in Videos\\Fragloop, split into Screenshots, Replay Buffer and
Recordings.
"""
import ctypes
import ctypes.wintypes
import datetime
import itertools
import math
import os
import shutil
import subprocess
import sys
import threading
import time
import wave
import winreg
from pathlib import Path

import pyaudiowpatch as pyaudio
import pystray
import comtypes
import mobile
from PIL import Image, ImageDraw
from pycaw.pycaw import AudioUtilities

def _app_dir():
    # one-folder build: the engine lives next to the exe, not in the bundle
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_DIR = _app_dir()
FFMPEG = APP_DIR / "ffmpeg.exe"
FFPROBE = APP_DIR / "ffprobe.exe"
LOG = Path(os.environ["LOCALAPPDATA"]) / "Fragloop" / "recorder.log"
OUT_DIR = Path(os.environ["USERPROFILE"]) / "Videos" / "Fragloop"
SHOT_DIR = OUT_DIR / "Screenshots"
REPLAY_DIR = OUT_DIR / "Replay Buffer"
RECORD_DIR = OUT_DIR / "Recordings"


def _display_hz():
    """Current refresh rate of the primary display, or 0 if unknown."""
    hdc = ctypes.windll.user32.GetDC(0)
    if not hdc:
        return 0
    try:
        hz = int(ctypes.windll.gdi32.GetDeviceCaps(hdc, 116))  # VREFRESH
    finally:
        ctypes.windll.user32.ReleaseDC(0, hdc)
    return hz if 24 <= hz <= 500 else 0


RECORD_FPS = 75                # capture cap, and fallback if the display rate is unknown
SOFTWARE_FPS = 60              # libx265 cannot keep up with high frame rates on most CPUs
VIDEO_BITRATE = 80             # Mbps fallback; Preferences can set 20-200
BITRATE_MIN, BITRATE_MAX = 20, 200
# Hardware HEVC first, software HEVC last. Every path encodes 10-bit HEVC at
# the configured bitrate.
ENCODERS = ("hevc_nvenc", "hevc_amf", "hevc_qsv", "libx265")
ENCODER_PROBE_TIMEOUT = 15     # seconds; a stuck driver must not wedge startup
_encoder_cache = None
_encoder_lock = threading.Lock()
HOTKEY_VK = 0x47               # G
SHOT_VK = 0x46                 # F
HOTKEY_MODS = 0x0001 | 0x4000  # Alt | MOD_NOREPEAT

BUFFER_DIR = Path(os.environ["LOCALAPPDATA"]) / "Fragloop" / "buffer"
REPLAY_SECONDS = 300           # default; Preferences can set 60-900 s
SEGMENT_SECONDS = 2            # small chunks keep the freshest tail on disk
BUFFER_START_WAIT = 5          # wait for the buffer's first segment before recording
REPLAY_SECONDS_OVERRIDE = None  # tests pin a short buffer
AUDIO_ROTATE_SECONDS = 300     # rolling audio chunk size
KEEP_AUDIO_FILES = 12          # ~1 h, so a long manual recording keeps its audio
PROBE_TIMEOUT = 10             # seconds; a stuck ffprobe must not wedge a save
CONCAT_TIMEOUT = 300           # seconds; enough for a 15-minute replay concat
MUX_TIMEOUT = 600              # seconds; video copy + AAC + faststart
SHOT_TIMEOUT = 20              # seconds; one frame from the GPU
STOP_TIMEOUT = 15              # seconds; let ffmpeg finalize on stop
LOG_MAX_BYTES = 1_000_000      # rotate so the log cannot grow without bound
RECORD_MIN_FREE = 2 * 2**30    # don't start a clip that cannot fit
TEMP_MAX_AGE = 3600            # leave active tails alone; prune crashed ones later


def _replay_seconds():
    """Read the Preferences slider without pulling Qt into the engine."""
    if REPLAY_SECONDS_OVERRIDE is not None:
        return int(REPLAY_SECONDS_OVERRIDE)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Fragloop\Studio") as key:
            value, _ = winreg.QueryValueEx(key, "replay_seconds")
        return min(900, max(60, int(value)))
    except (OSError, ValueError, TypeError):
        return REPLAY_SECONDS


def _video_bitrate():
    """Read the Preferences bitrate slider, clamped to its 20-200 Mbps range."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Fragloop\Studio") as key:
            value, _ = winreg.QueryValueEx(key, "video_bitrate")
        return min(BITRATE_MAX, max(BITRATE_MIN, int(value)))
    except (OSError, ValueError, TypeError):
        return VIDEO_BITRATE


def _encoder_args(mbps, encoder):
    """10-bit HEVC settings; every encoder gets the same quality target."""
    maxrate = f"{round(mbps * 1.375)}M"
    bufsize = f"{round(mbps * 2.75)}M"
    if encoder == "hevc_nvenc":
        return [
            "-c:v", "hevc_nvenc", "-preset", "p1", "-tune", "hq",
            "-profile:v", "main10", "-highbitdepth", "1",
            "-pix_fmt", "p010le",
            "-rc", "vbr", "-b:v", f"{mbps}M",
            "-maxrate", maxrate, "-bufsize", bufsize, "-bf", "0",
        ]
    if encoder == "hevc_amf":
        return [
            "-c:v", "hevc_amf", "-usage", "transcoding",
            "-quality", "quality", "-rc", "vbr_peak",
            "-profile:v", "main10", "-bitdepth", "10",
            "-b:v", f"{mbps}M", "-maxrate", maxrate, "-bufsize", bufsize,
            "-pix_fmt", "p010le",
        ]
    if encoder == "hevc_qsv":
        return [
            "-c:v", "hevc_qsv", "-preset", "medium",
            "-profile:v", "main10",
            "-b:v", f"{mbps}M", "-maxrate", maxrate, "-bufsize", bufsize,
            "-pix_fmt", "p010le",
        ]
    return [
        "-c:v", "libx265", "-preset", "ultrafast", "-tune", "zerolatency",
        "-pix_fmt", "yuv420p10le",
        "-b:v", f"{mbps}M", "-maxrate", maxrate, "-bufsize", bufsize,
        "-x265-params", "open-gop=0:log-level=error",
    ]


def _video_args(mbps, encoder=None):
    """Video args shared by the replay buffer and manual recordings."""
    encoder = encoder or _encoder()
    args = _encoder_args(mbps, encoder)
    if encoder == "hevc_nvenc":
        # NVENC converts RGB to 10-bit YUV on the GPU, so it can take the
        # downloaded BGRA frames directly instead of swscale converting on CPU.
        args[args.index("-pix_fmt") + 1] = "bgra"
    return args


def _encoder_works(encoder):
    """One-frame probe, so a missing or broken encoder is skipped early."""
    cmd = [
        str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "color=black:s=256x144:r=30",
        "-frames:v", "1", "-pix_fmt", "p010le",
        *_encoder_args(20, encoder),
        "-f", "null", "-",
    ]
    try:
        r = subprocess.run(cmd, capture_output=True,
                           check=False,
                           timeout=ENCODER_PROBE_TIMEOUT,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def _pick_encoder():
    for name in ENCODERS:
        if _encoder_works(name):
            return name
    return ENCODERS[-1]  # the real encode will report why nothing worked


def _encoder():
    global _encoder_cache
    if _encoder_cache is None:
        with _encoder_lock:
            if _encoder_cache is None:
                name = _pick_encoder()
                _encoder_cache = name
                _log(f"video encoder: {name}")
                if name == "libx265":
                    _notify("No GPU encoder found - using software HEVC")
    return _encoder_cache


def _capture_fps(encoder=None):
    # 75 keeps the capture smooth without paying the 120 fps duplication and
    # NVENC cost; it is still above 60, so fast motion survives.
    cap = SOFTWARE_FPS if encoder == "libx265" else RECORD_FPS
    return min(_display_hz() or cap, cap)


def _capture_filter(encoder):
    # ddagrab's D3D11 frames belong to the display adapter; on hybrid laptops
    # that is the iGPU, which NVENC cannot open a session on (exit -2). Hand
    # every encoder system-memory frames so NVENC uses its own GPU instead.
    vf = "hwdownload,format=bgra"
    if encoder == "hevc_nvenc":
        # NVENC's RGB input path tags the stream full-range GBR; the pixels
        # are really limited-range BT.709, and setparams changes only the tags.
        vf += ",setparams=range=limited:colorspace=bt709"
    return ["-vf", vf]


def _keyframe_args(fps, seconds, encoder):
    args = ["-g", str(fps * seconds),
            "-force_key_frames", f"expr:gte(t,n_forced*{seconds})"]
    if encoder == "hevc_nvenc":
        args += ["-forced-idr", "1"]
    elif encoder == "hevc_qsv":
        args += ["-forced_idr", "1"]
    return args


def _mic_setting():
    """None when the mic is off, else the chosen device name ('' = default)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Fragloop\Studio") as key:
            enabled, _ = winreg.QueryValueEx(key, "mic_enabled")
            try:
                device, _ = winreg.QueryValueEx(key, "mic_device")
            except OSError:
                device = ""
    except OSError:
        return None
    if str(enabled).strip().lower() not in ("1", "true", "yes"):
        return None
    return str(device).strip()


def _set_setting(name, value):
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                              r"Software\Fragloop\Studio") as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, str(value))
    except OSError as e:
        _log(f"setting write failed: {e!r}")


def _mic_device(pa, name):
    """The chosen WASAPI input, or Windows' default input for ''."""
    wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
    if name:
        for dev in pa.get_device_info_generator():
            if (dev["hostApi"] == wasapi["index"]
                    and dev["maxInputChannels"] > 0
                    and not dev.get("isLoopbackDevice")
                    and dev["name"] == name):
                return dev
        return None
    index = wasapi.get("defaultInputDevice", -1)
    try:
        dev = pa.get_device_info_by_index(index)
        return None if dev.get("isLoopbackDevice") else dev
    except Exception:
        return None


def _default_input_name(pa):
    try:
        return _mic_device(pa, "")["name"]
    except Exception:
        return None


def _save_segments():
    return _replay_seconds() // SEGMENT_SECONDS + 1


def _keep_segments():
    return _save_segments() + 5

# Seconds of audio to trim from the end, measured with a white flash + 1 kHz
# tone that was primed so PyAudio's cold start could not skew the timing.
AUDIO_SYNC_BY_DEVICE = {"JBL": -0.084, "Realtek": 0.134}
# Manual (Alt+G) files close differently; Bluetooth needed its own value.
AUDIO_MANUAL_SYNC_BY_DEVICE = {"JBL": 0.088}
AUDIO_SYNC_SECONDS = -0.025    # fallback when the endpoint is unknown
# A loopback stream can answer the device switch but stay silent for good,
# blocking loopback capture for every other app too. The endpoint's own peak
# meter shows when sound is playing, so a stream that delivers nothing while
# the endpoint is loud gets torn down and reopened.
AUDIO_WATCH_SECONDS = 1        # how often the output endpoint is checked
AUDIO_STALL_TICKS = 2          # playing seconds with no captured audio -> reopen
AUDIO_REOPEN_SECONDS = 10      # backoff between stream rebuild attempts
AUDIO_PEAK_EPS = 1e-5          # endpoint peak that counts as playing
# Microphones report later than loopback and vary by endpoint. This is a
# starting point; the per-device table above also applies to mic names.
MIC_SYNC_SECONDS = -0.05
# The file mtime is when the muxer last wrote, just before the encoder
# flushes its queue. Measured with a flash + 1 kHz tone: a 2 s segment
# trails its mtime by ~0.03 s.
REPLAY_MTIME_LAG = 0.025
# A manual file starts ~0.2 s after ffmpeg is launched. Anchor its audio to
# that launch time plus the clip duration, never to the file's close time:
# closing a long file can take many seconds and would shift the track early.
MANUAL_START_LAG = 0.20
# Realtek's loopback pipeline delays captured sound beyond the startup anchor.
MANUAL_LOOPBACK_LAG_BY_DEVICE = {"Realtek": 0.14}

try:
    LOG.parent.mkdir(parents=True, exist_ok=True)
except OSError:
    pass  # logging is best-effort; _log() already tolerates a blocked folder
for _capture_dir in (SHOT_DIR, REPLAY_DIR, RECORD_DIR):
    try:
        _capture_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass  # blocked folders must not stop the engine from starting

_lock = threading.Lock()
_log_lock = threading.Lock()
_quitting = False
_icon = None
_proc = None
_recording = False
_final = None
_video = None
_video_started = 0.0
_audio_started = 0.0
_audio_device_name = ""
_wav = None
_audio_ok = False
_audio_from_buffer = False
_manual_audio_keep = False     # keep buffer PCM until a manual clip is muxed
_manual_video_keep = False     # keep buffer segments until a manual clip is muxed
_manual_segments = None        # segments that existed before the manual clip
_manual_first = None           # newest closed segment at start (pre-roll)
_audio_ready = threading.Event()
_audio_stop = threading.Event()
_audio_thread = None

_buffer_on = False
_buffer_proc = None
_buffer_thread = None
_buffer_stop = threading.Event()
_buf_audio_stop = threading.Event()
_buf_audio_thread = None
_buf_audio_fh = None
_buf_audio_lock = threading.Lock()
_buf_rate = 48000
_buf_channels = 2
_buffer_cuts = []              # audio byte ranges lost to buffer restarts

_mic_stop = threading.Event()
_mic_ready = threading.Event()
_mic_thread = None
_mic_fh = None
_mic_session = None            # first PCM chunk of the current on-session
_mic_lock = threading.Lock()
_mic_from_buffer = False
_mic_manual = False
_mic_state = {"pa": None, "stream": None, "dev": None, "rate": 48000,
              "ch": 1, "t0": 0.0, "frames": 0, "cb_bytes": 0}
_tail_seq = itertools.count()
# PortAudio initializes globally; two PyAudio instances opening at once (the
# loopback and mic loops both start with the buffer) can fail or crash.
_pa_lock = threading.RLock()


def _icon_image(color):
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((6, 6, 58, 58), fill=color)
    d.ellipse((24, 24, 40, 40), fill="white")
    return img


def _notify(text):
    try:
        if _icon:
            _icon.notify(text, "Fragloop")
    except Exception:
        pass  # a notification must never take a worker down


def _log(text):
    # A full disk or AV lock must never take down the hotkey loop or a
    # capture thread; logging is best-effort.
    try:
        with _log_lock:
            try:
                if LOG.stat().st_size > LOG_MAX_BYTES:
                    LOG.replace(LOG.with_name(LOG.name + ".1"))
            except OSError:
                pass
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")
    except OSError:
        pass


def _log_ffmpeg_tail(path, label):
    """Put FFmpeg's actual error in recorder.log; its exit code alone is opaque."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 4000))
            text = f.read().decode("utf-8", "replace").strip()
    except OSError:
        return
    if text:
        _log(f"{label} ffmpeg stderr: {text[-1500:]}")


def _auto_send(path):
    """Hand a freshly saved clip to the phone export; never blocks a save."""
    try:
        mobile.auto_export(path, _log)
    except Exception as e:
        _log(f"auto-export error: {e!r}")


def _loopback_device(pa, name=None):
    # PortAudio's device list is built once per Pa_Initialize and can still
    # name the old default output after a switch. The endpoint Windows reports
    # now wins, so a reopened stream never lands on the stale device.
    if name:
        loop = next((d for d in pa.get_loopback_device_info_generator()
                     if name in d["name"]), None)
        if loop:
            return loop
    wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
    dev = pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
    if not dev.get("isLoopbackDevice"):
        dev = next((d for d in pa.get_loopback_device_info_generator()
                    if dev["name"] in d["name"]), None)
    if not dev:
        raise RuntimeError("no loopback device for the default output")
    return dev


class _IAudioMeterInformation(comtypes.IUnknown):
    _iid_ = comtypes.GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
    _methods_ = [
        comtypes.COMMETHOD([], comtypes.HRESULT, "GetPeakValue",
                           (["out"], ctypes.POINTER(ctypes.c_float),
                            "pfPeak")),
    ]


def _default_output_info():
    """Windows' current default playback endpoint: (friendly name, peak).

    PortAudio caches the default device while any PyAudio instance is alive,
    so the fresh instance in _buf_audio_open() is what makes a switch take
    effect. The endpoint peak tells a quiet endpoint apart from a dead
    loopback stream: WASAPI sends no packets while silent, so receiving
    nothing is only a fault when the endpoint is actually playing.
    """
    name, peak = None, 0.0
    try:
        comtypes.CoInitialize()
        sp = AudioUtilities.GetSpeakers()
        name = sp.FriendlyName
        meter = sp._dev.Activate(_IAudioMeterInformation._iid_,
                                 comtypes.CLSCTX_ALL, None)
        peak = float(meter.QueryInterface(_IAudioMeterInformation)
                     .GetPeakValue())
    except Exception:
        pass
    return name, peak


def _audio_loop():
    """Capture the default output device's loopback into _wav (no mic)."""
    global _audio_ok, _audio_started, _audio_device_name
    pa = stream = wf = None
    lock = threading.Lock()
    stop = _audio_stop
    rate, channels, frame_bytes, t0 = 48000, 2, 4, 0.0
    dev_name = ""
    cb_bytes = 0

    def pad():
        # shortcut: Bluetooth endpoints deliver nothing while silent; pad
        # zeros by wall clock so the WAV stays in sync with the video
        gap = int((time.monotonic() - t0) * rate) - wf.tell()
        if gap > 0:
            wf.writeframes(b"\x00" * (min(gap, rate) * frame_bytes))

    def on_frames(in_data, frame_count, time_info, status):
        nonlocal cb_bytes
        with lock:
            try:
                pad()
                wf.writeframes(in_data)
                cb_bytes += len(in_data)
            except Exception:
                pass
        return None, pyaudio.paContinue

    def close_stream():
        nonlocal pa, stream
        try:
            if stream:
                stream.stop_stream()
                stream.close()
        except Exception:
            pass
        stream = None
        try:
            if pa:
                pa.terminate()
        except Exception:
            pass
        pa = None

    def open_stream():
        nonlocal pa, stream, wf, rate, channels, frame_bytes, dev_name
        global _audio_device_name
        with _pa_lock:
            close_stream()
            new_pa = pyaudio.PyAudio()
            try:
                dev = _loopback_device(new_pa, _default_output_info()[0])
                new_rate = int(dev["defaultSampleRate"])
                new_ch = int(dev["maxInputChannels"])
                if wf is not None and (new_rate != rate
                                       or new_ch != channels):
                    raise RuntimeError(
                        f"output format changed to {new_rate} Hz "
                        f"{new_ch} ch")
                if wf is None:
                    rate, channels, frame_bytes = new_rate, new_ch, new_ch * 2
                    wf = wave.open(str(_wav), "wb")
                    wf.setnchannels(channels)
                    wf.setsampwidth(2)
                    wf.setframerate(rate)
                new_stream = new_pa.open(
                    format=pyaudio.paInt16, channels=channels, rate=rate,
                    frames_per_buffer=1024, input=True,
                    input_device_index=dev["index"],
                    stream_callback=on_frames, start=False)
            except Exception:
                try:
                    new_pa.terminate()
                except Exception:
                    pass
                raise
            pa, stream = new_pa, new_stream
            dev_name = dev["name"]
            _audio_device_name = dev_name
            new_stream.start_stream()
        return dev

    try:
        open_stream()
        _audio_ok = True
        t0 = time.monotonic()
        _audio_started = time.time()
        _audio_ready.set()

        def padder():
            while not stop.is_set():
                time.sleep(0.05)
                with lock:
                    try:
                        pad()
                    except Exception:
                        pass

        threading.Thread(target=padder, daemon=True).start()
        last_reopen = 0.0
        stalled = 0
        cb_seen = cb_bytes
        while not stop.wait(AUDIO_WATCH_SECONDS):
            now = time.monotonic()
            grew = cb_bytes > cb_seen
            cb_seen = cb_bytes
            if stream is None:
                if now - last_reopen >= AUDIO_REOPEN_SECONDS:
                    try:
                        dev = open_stream()
                        _log(f"audio restarted: {dev['name']}")
                        stalled = 0
                    except Exception as e:
                        _log(f"audio restart failed: {e}")
                    last_reopen = now
                    cb_seen = cb_bytes
                continue
            current, peak = _default_output_info()
            if current and current not in dev_name:
                _log(f"audio switched: {dev_name} -> {current}")
                try:
                    dev = open_stream()
                    _log(f"audio restarted: {dev['name']}")
                    stalled = 0
                except Exception as e:
                    _log(f"audio restart failed: {e}")
                last_reopen = now
                cb_seen = cb_bytes
                continue
            if grew or peak <= AUDIO_PEAK_EPS:
                stalled = 0
                if grew:
                    last_reopen = 0.0
            else:
                stalled += 1
                if (stalled >= AUDIO_STALL_TICKS
                        and now - last_reopen >= AUDIO_REOPEN_SECONDS):
                    try:
                        dev = open_stream()
                        _log("audio silent while playing; reopened "
                             f"{dev['name']}")
                    except Exception as e:
                        _log(f"audio reopen failed: {e}")
                    last_reopen = now
                    stalled = 0
                    cb_seen = cb_bytes
    except Exception as e:
        _audio_ok = False
        _log(f"audio failed: {e}")
    finally:
        _audio_ready.set()
        with _pa_lock:
            close_stream()
        try:
            if wf:
                wf.close()
        except Exception:
            pass


_audio_state = {"pa": None, "stream": None, "dev": None, "rate": 48000,
                "ch": 2, "t0": 0.0, "frames": 0, "cb_bytes": 0}


def _pcm_pad(fh, st):
    """Fill an open PCM file up to wall clock. Caller holds its lock."""
    # Keep a small reserve so silence is never written ahead of live
    # samples that arrive a callback late.
    gap = (int((time.monotonic() - st["t0"]) * st["rate"])
           - st["frames"] - int(st["rate"] * 0.05))
    if gap > 0:
        n = min(gap, st["rate"])
        fh.write(b"\x00" * (n * st["ch"] * 2))
        st["frames"] += n


def _buf_audio_pad():
    """Fill the open file up to wall clock. Call with _buf_audio_lock held."""
    if _buf_audio_fh is not None:
        _pcm_pad(_buf_audio_fh, _audio_state)


def _buf_audio_new_file(rate=None, channels=None):
    """Pad/close the old PCM and start a new one. Call with the lock held."""
    global _buf_audio_fh, _buf_rate, _buf_channels
    st = _audio_state
    if _buf_audio_fh is not None:
        try:
            _buf_audio_pad()
            _buf_audio_fh.close()
        except Exception:
            pass
    if rate is not None:
        st["rate"], st["ch"] = int(rate), int(channels)
    _buf_audio_fh = open(BUFFER_DIR / f"aud_{time.time():.3f}.pcm", "wb")
    _buf_rate, _buf_channels = st["rate"], st["ch"]
    st["t0"] = time.monotonic()
    st["frames"] = 0


def _buf_audio_cb(in_data, frame_count, time_info, status):
    st = _audio_state
    with _buf_audio_lock:
        try:
            if _buf_audio_fh is None:
                return None, pyaudio.paContinue
            _buf_audio_pad()
            _buf_audio_fh.write(in_data)
            st["frames"] += len(in_data) // (st["ch"] * 2)
            st["cb_bytes"] = st.get("cb_bytes", 0) + len(in_data)
            if st["frames"] >= st["rate"] * AUDIO_ROTATE_SECONDS:
                _buf_audio_new_file()
        except Exception:
            pass
    return None, pyaudio.paContinue


def _buf_audio_close():
    st = _audio_state
    with _pa_lock:
        try:
            if st["stream"]:
                st["stream"].stop_stream()
                st["stream"].close()
        except Exception:
            pass
        st["stream"] = None
        try:
            if st["pa"]:
                st["pa"].terminate()
        except Exception:
            pass
        st["pa"] = None


def _buf_audio_open():
    """(Re)create PyAudio and the loopback stream at the current device."""
    global _buf_audio_fh
    st = _audio_state
    with _pa_lock:
        _buf_audio_close()
        st["pa"] = pyaudio.PyAudio()
        dev = _loopback_device(st["pa"], _default_output_info()[0])
        rate, ch = int(dev["defaultSampleRate"]), int(dev["maxInputChannels"])
        with _buf_audio_lock:
            same = (_buf_audio_fh is not None
                    and rate == st["rate"] and ch == st["ch"])
            if not same:
                if _buf_audio_fh is not None:
                    # Old chunks are in another format; mixing rates would
                    # corrupt the timeline, so drop them and start clean.
                    try:
                        _buf_audio_pad()
                    except Exception:
                        pass
                    try:
                        _buf_audio_fh.close()
                    except Exception:
                        pass
                    _buf_audio_fh = None
                    for p in BUFFER_DIR.glob("aud_*.pcm"):
                        try:
                            p.unlink()
                        except OSError:
                            pass
                _buf_audio_new_file(rate, ch)
        st["dev"] = dev
        st["stream"] = st["pa"].open(
            format=pyaudio.paInt16, channels=ch, rate=rate,
            frames_per_buffer=1024, input=True,
            input_device_index=dev["index"],
            stream_callback=_buf_audio_cb, start=False)
        st["stream"].start_stream()
    return dev


def _buffer_audio_loop():
    """Continuous loopback capture. The wall clock drives the timeline.

    WASAPI loopback sends no packets at all while the endpoint is silent,
    so silence must be padded by this loop, not waited for. Reopens only
    happen on device changes or errors and never reset the clock.
    """
    global _buf_audio_fh
    st = _audio_state
    last_check = last_reopen = 0.0
    stalled = cb_seen = 0
    try:
        comtypes.CoInitialize()
    except Exception:
        pass
    while not _buf_audio_stop.is_set():
        try:
            if st["stream"] is None:
                dev = _buf_audio_open()
                _log(f"buffer audio started: {dev['name']}")
                stalled = 0
                cb_seen = st.get("cb_bytes", 0)
            time.sleep(0.05)
            with _buf_audio_lock:
                _buf_audio_pad()
                # WASAPI sends no callbacks while the endpoint is silent, so
                # rotation cannot live only in the callback or one PCM file
                # grows for the whole silent stretch.
                if (_buf_audio_fh is not None and st["rate"] > 0
                        and st["frames"] >= st["rate"] * AUDIO_ROTATE_SECONDS):
                    _buf_audio_new_file()
                try:
                    _buf_audio_fh.flush()
                except Exception:
                    pass
            now = time.monotonic()
            # Follow the Windows default output when the user switches
            # speakers/headphones; otherwise loopback stays on the old device.
            if now - last_check >= AUDIO_WATCH_SECONDS:
                last_check = now
                current, peak = _default_output_info()
                grew = st.get("cb_bytes", 0) > cb_seen
                cb_seen = st.get("cb_bytes", 0)
                if current and current not in st["dev"]["name"]:
                    _log(f"buffer audio switched: {st['dev']['name']} -> "
                         f"{current}")
                    _buf_audio_open()
                    last_reopen = 0.0
                    stalled = 0
                    cb_seen = st.get("cb_bytes", 0)
                else:
                    if grew or peak <= AUDIO_PEAK_EPS:
                        stalled = 0
                    else:
                        stalled += 1
                    if (stalled >= AUDIO_STALL_TICKS
                            and now - last_reopen >= AUDIO_REOPEN_SECONDS):
                        dev = _buf_audio_open()
                        _log("buffer audio silent while playing; reopened "
                             f"{dev['name']}")
                        last_reopen = now
                        stalled = 0
                        cb_seen = st.get("cb_bytes", 0)
                    elif grew:
                        last_reopen = 0.0
        except Exception as e:
            _log(f"buffer audio error: {e!r}")
            _buf_audio_close()
            time.sleep(1)
    _buf_audio_close()
    with _buf_audio_lock:
        try:
            if _buf_audio_fh:
                _buf_audio_fh.close()
        except Exception:
            pass
        _buf_audio_fh = None


def _mic_new_file(rate=None, channels=None):
    """Pad/close the old PCM and start a new one. Call with the lock held."""
    global _mic_fh
    st = _mic_state
    if _mic_fh is not None:
        try:
            _pcm_pad(_mic_fh, st)
            _mic_fh.close()
        except Exception:
            pass
    if rate is not None:
        st["rate"], st["ch"] = int(rate), int(channels)
    _mic_fh = open(BUFFER_DIR / f"mic_{time.time():.3f}.pcm", "wb")
    st["t0"] = time.monotonic()
    st["frames"] = 0


def _mic_cb(in_data, frame_count, time_info, status):
    st = _mic_state
    with _mic_lock:
        try:
            if _mic_fh is None:
                return None, pyaudio.paContinue
            _pcm_pad(_mic_fh, st)
            _mic_fh.write(in_data)
            st["frames"] += len(in_data) // (st["ch"] * 2)
            st["cb_bytes"] = st.get("cb_bytes", 0) + len(in_data)
            if st["frames"] >= st["rate"] * AUDIO_ROTATE_SECONDS:
                _mic_new_file()
        except Exception:
            pass
    return None, pyaudio.paContinue


def _mic_close():
    st = _mic_state
    with _pa_lock:
        try:
            if st["stream"]:
                st["stream"].stop_stream()
                st["stream"].close()
        except Exception:
            pass
        st["stream"] = None
        try:
            if st["pa"]:
                st["pa"].terminate()
        except Exception:
            pass
        st["pa"] = None


def _mic_open(setting):
    """(Re)create PyAudio and the chosen mic stream at its native format."""
    global _mic_fh, _mic_session
    st = _mic_state
    with _pa_lock:
        _mic_close()
        st["pa"] = pyaudio.PyAudio()
        dev = _mic_device(st["pa"], setting)
        if dev is None:
            raise RuntimeError("chosen microphone is not connected")
        rate = int(dev["defaultSampleRate"])
        ch = max(1, min(2, int(dev["maxInputChannels"])))
        with _mic_lock:
            same = _mic_fh is not None and rate == st["rate"] and ch == st["ch"]
            if not same:
                if _mic_fh is not None:
                    # Old chunks are in another format; mixing rates would
                    # corrupt the timeline, so drop them and start clean.
                    try:
                        _pcm_pad(_mic_fh, st)
                    except Exception:
                        pass
                    try:
                        _mic_fh.close()
                    except Exception:
                        pass
                    _mic_fh = None
                    for p in BUFFER_DIR.glob("mic_*.pcm"):
                        try:
                            p.unlink()
                        except OSError:
                            pass
                _mic_new_file(rate, ch)
                _mic_session = Path(_mic_fh.name)
        st["dev"] = dev
        _log(f"microphone opening: {dev['name']} {rate} Hz {ch} ch "
             f"(index {dev['index']})")
        st["stream"] = st["pa"].open(
            format=pyaudio.paInt16, channels=ch, rate=rate,
            frames_per_buffer=1024, input=True,
            input_device_index=dev["index"],
            stream_callback=_mic_cb, start=False)
        st["stream"].start_stream()
    _mic_ready.set()
    return dev


def _mic_loop():
    """Capture the chosen mic into rotating PCM chunks, or idle when off."""
    global _mic_fh
    st = _mic_state
    last_check = last_watch = last_reopen = 0.0
    stalled = cb_seen = 0
    try:
        comtypes.CoInitialize()
    except Exception:
        pass
    while not _mic_stop.is_set():
        try:
            setting = _mic_setting()
            if setting is None:
                if st["stream"] is not None:
                    _mic_close()
                with _mic_lock:
                    try:
                        if _mic_fh:
                            _pcm_pad(_mic_fh, st)
                            _mic_fh.close()
                    except Exception:
                        pass
                    _mic_fh = None
                time.sleep(0.2)
                continue
            if st["stream"] is None:
                dev = _mic_open(setting)
                _log(f"microphone started: {dev['name']}")
                stalled = 0
                cb_seen = st.get("cb_bytes", 0)
            time.sleep(0.05)
            with _mic_lock:
                if _mic_fh is not None:
                    _pcm_pad(_mic_fh, st)
                    if st["frames"] >= st["rate"] * AUDIO_ROTATE_SECONDS:
                        _mic_new_file()
                    try:
                        _mic_fh.flush()
                    except Exception:
                        pass
            now = time.monotonic()
            # Follow a device change without restarting the buffer.
            if now - last_check >= 5:
                last_check = now
                want = setting or _default_input_name(st["pa"])
                if want and st["dev"] and want != st["dev"]["name"]:
                    _log(f"microphone switched: {st['dev']['name']} -> "
                         f"{want}")
                    _mic_open(want)
                    stalled = 0
                    cb_seen = st.get("cb_bytes", 0)
            # A live microphone sends callbacks even in silence, so no bytes
            # arriving at all means the stream stalled and must be rebuilt.
            if now - last_watch >= AUDIO_WATCH_SECONDS:
                last_watch = now
                grew = st.get("cb_bytes", 0) > cb_seen
                cb_seen = st.get("cb_bytes", 0)
                if grew:
                    stalled = 0
                    last_reopen = 0.0
                else:
                    stalled += 1
                    if (stalled >= AUDIO_STALL_TICKS
                            and now - last_reopen >= AUDIO_REOPEN_SECONDS):
                        dev = _mic_open(setting)
                        _log(f"microphone silent; reopened {dev['name']}")
                        last_reopen = now
                        stalled = 0
                        cb_seen = st.get("cb_bytes", 0)
        except Exception as e:
            _log(f"microphone error: {e!r}")
            _mic_close()
            time.sleep(1)
    _mic_close()
    with _mic_lock:
        try:
            if _mic_fh:
                _mic_fh.close()
        except Exception:
            pass
        _mic_fh = None


def _apply_cuts(data, path, cuts):
    """Drop PCM samples written while the video pipeline was restarting."""
    ranges = []
    for start, first, end, last in cuts:
        if path == start == end:
            ranges.append((first, last))
        elif path == start:
            ranges.append((first, len(data)))
        elif path == end:
            ranges.append((0, last))
    if not ranges:
        return data
    out, cursor = [], 0
    for first, last in sorted(ranges):
        first, last = max(first, cursor), min(last, len(data))
        if last > first:
            out.append(data[cursor:first])
            cursor = last
    out.append(data[cursor:])
    return b"".join(out)


def _pcm_tail(pattern, rate, channels, dur, end_time, sync, cuts=(),
              files=None):
    """Build a WAV holding the last `dur` seconds of `pattern` PCM files."""
    frame_bytes = channels * 2
    need = max(0, int(dur * rate)) * frame_bytes
    # video ends when the last closed segment was finished; drop the audio
    # recorded since then, *before* cutting to `need`. The sync value trims
    # a little extra because captured audio runs early vs. the video.
    drop = max(0, int((time.time() - end_time + sync) * rate)) * frame_bytes
    keep = need + drop
    cuts = tuple(cuts)
    if files is None:
        files = sorted(BUFFER_DIR.glob(pattern))
    else:
        files = sorted(files)
    # Restart gaps are removed below, so read that much extra audio. A gap
    # that spans a rotation can outlast a minute of retries, so measure the
    # skipped bytes in the files instead of assuming 5 s.
    order = {p: i for i, p in enumerate(files)}
    extra = 0
    for start, first, end, last in cuts:
        i, j = order.get(start), order.get(end)
        if start == end:
            extra += max(0, last - first)
        elif i is not None and j is not None and i < j:
            try:
                extra += max(0, files[i].stat().st_size - first)
            except OSError:
                extra += rate * frame_bytes * 60
            extra += last
        elif j is not None:
            extra += last  # the start chunk was already pruned
    chunks, total = [], 0
    for p in reversed(files):
        try:
            data = p.read_bytes()
        except OSError:
            continue
        chunks.append((p, data))
        total += len(data)
        if total >= keep + extra + rate * frame_bytes:
            break
    # Trim the audio recorded after the last closed segment *before* cutting
    # restart gaps: a gap inside that tail would otherwise be cut twice and
    # shift the whole replay early.
    while chunks and drop:
        p, data = chunks[0]
        if len(data) <= drop:
            drop -= len(data)
            chunks.pop(0)
        else:
            chunks[0] = (p, data[:-drop])
            drop = 0
    if cuts:
        chunks = [(p, _apply_cuts(data, p, cuts)) for p, data in chunks]
    data = b"".join(reversed([data for _, data in chunks]))
    data = data[-need:] if need else b""
    if len(data) < need:
        # buffer just started: pad the start so the track stays aligned
        data = b"\x00" * (need - len(data)) + data
    path = BUFFER_DIR / f"tail_{next(_tail_seq)}_{time.time():.3f}.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data)
    return path


def _buffer_audio_tail(dur, end_time, manual=False, cuts=()):
    """Build a WAV holding the last `dur` seconds of buffer audio."""
    with _buf_audio_lock:
        rate, channels = _buf_rate, _buf_channels
        dev_name = (_audio_state["dev"] or {}).get("name", "")
    sync = None
    if manual:
        sync = next((v for k, v in AUDIO_MANUAL_SYNC_BY_DEVICE.items()
                     if k in dev_name), None)
    if sync is None:
        sync = next((v for k, v in AUDIO_SYNC_BY_DEVICE.items()
                     if k in dev_name), AUDIO_SYNC_SECONDS)
    with _buf_audio_lock:
        try:
            _buf_audio_fh.flush()
        except Exception:
            pass
    return _pcm_tail("aud_*.pcm", rate, channels, dur, end_time, sync,
                     cuts=cuts)


def _mic_tail(dur, end_time, manual=False, cuts=()):
    """Build the mic WAV for the same window, or None when it is off."""
    if _mic_setting() is None:
        return None
    with _mic_lock:
        rate, channels = _mic_state["rate"], _mic_state["ch"]
        dev_name = (_mic_state["dev"] or {}).get("name", "")
        try:
            if _mic_fh:
                _mic_fh.flush()
        except Exception:
            pass
    # Turning the mic off closes its chunk; on the next enable a new chunk
    # starts. Older chunks are another session and must play as silence, not
    # reappear at the end of the next replay.
    files = sorted(BUFFER_DIR.glob("mic_*.pcm"))
    if _mic_session is not None:
        files = [p for p in files if p.name >= _mic_session.name]
    if not files:
        return None
    sync = None
    if manual:
        sync = next((v for k, v in AUDIO_MANUAL_SYNC_BY_DEVICE.items()
                     if k in dev_name), None)
    if sync is None:
        sync = next((v for k, v in AUDIO_SYNC_BY_DEVICE.items()
                     if k in dev_name), MIC_SYNC_SECONDS)
    return _pcm_tail("mic_*.pcm", rate, channels, dur, end_time, sync,
                     cuts=cuts, files=files)


def _audio_marks():
    """Byte positions in the open PCM files, used to cut a restart gap."""
    marks = {}
    with _buf_audio_lock:
        try:
            _buf_audio_pad()
            if _buf_audio_fh is not None:
                marks["aud"] = (Path(_buf_audio_fh.name), _buf_audio_fh.tell())
        except Exception:
            pass
    with _mic_lock:
        try:
            if _mic_fh is not None:
                _pcm_pad(_mic_fh, _mic_state)
                marks["mic"] = (Path(_mic_fh.name), _mic_fh.tell())
        except Exception:
            pass
    return marks


def _record_audio_cut(before, after):
    """Remember audio written between two marks so a replay can drop it."""
    for key, (end_path, end_off) in after.items():
        start_path, start_off = before.get(key, (end_path, 0))
        if start_path == end_path and end_off <= start_off:
            continue
        _buffer_cuts.append((start_path, start_off, end_path, end_off))


def _audio_args(wav, mic):
    """ffmpeg audio inputs and maps for loopback and/or mic (video is 0)."""
    inputs = []
    if wav:
        inputs += ["-i", str(wav)]
    if mic:
        inputs += ["-i", str(mic)]
    if wav and mic:
        return inputs, ["-filter_complex",
                        ("[1:a][2:a]amix=inputs=2:duration=longest:"
                        "normalize=0,alimiter=limit=0.95:level=false[a]"),
                        "-map", "0:v", "-map", "[a]"]
    if inputs:
        return inputs, ["-map", "0:v", "-map", "1:a"]
    return [], []


def _probe_duration(path):
    try:
        out = subprocess.run(
            [str(FFPROBE), "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)],
            capture_output=True, check=False, text=True, timeout=PROBE_TIMEOUT,
            creationflags=subprocess.CREATE_NO_WINDOW).stdout.strip()
        value = float(out)
        return value if math.isfinite(value) and value >= 0 else 0.0
    except Exception:
        return 0.0


def _closed_segments():
    """Segments with data, oldest first; a restart can leave an empty one."""
    segs = []
    for p in sorted(BUFFER_DIR.glob("buf_*.mkv")):
        try:
            if p.stat().st_size:
                segs.append(p)
        except OSError:
            pass
    return segs


def _clip_segments(segs, before, first):
    """Buffer segments that belong to a manual clip, oldest first."""
    segs = [p for p in segs if p not in before]
    # The segment that was open at start is included above; add the one
    # before it so the clip does not lose its first frames to the boundary.
    if first and first.exists() and first not in segs:
        segs.insert(0, first)
    return segs


def _prune_buffer():
    # A long save reads the oldest segments for many seconds; deleting them
    # underneath ffmpeg either breaks the save or kills this thread via
    # PermissionError. The keep limit leaves only 10 s of slack beyond a save,
    # so skip deletion entirely while one is running.
    if not _save_lock.locked():
        for pat, keep in (("buf_*.mkv", _keep_segments()),
                          ("aud_*.pcm", KEEP_AUDIO_FILES),
                          ("mic_*.pcm", KEEP_AUDIO_FILES),
                          ("tail_*.wav", 0),
                          ("save_*.mkv", 0),
                          ("*.video.mkv", 0),
                          ("list_*.txt", 0)):
            # A manual clip can run past the ~1 h audio window; deleting a
            # chunk it still needs makes the clip start with silence.
            if _manual_audio_keep and pat in ("aud_*.pcm", "mic_*.pcm"):
                continue
            # A clip recorded from the buffer needs every segment it covers.
            if _manual_video_keep and pat == "buf_*.mkv":
                continue
            files = sorted(BUFFER_DIR.glob(pat))
            if keep:
                files = files[:-keep]
            for p in files:
                if not keep:
                    try:
                        if time.time() - p.stat().st_mtime < TEMP_MAX_AGE:
                            continue
                    except OSError:
                        continue
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
    if _buffer_cuts:
        try:
            _buffer_cuts[:] = [c for c in _buffer_cuts
                               if c[0].exists() or c[2].exists()]
        except OSError:
            pass
    try:
        # Keep 25% headroom over the configured bitrate, so a high slider
        # value cannot fill the disk before the buffer is pruned.
        per_min = (_video_bitrate() + 0.192) * 0.009375  # GB/min
        reserve = max(8, 2 + _replay_seconds() / 60 * per_min) * 2**30
        if shutil.disk_usage(BUFFER_DIR).free < reserve:
            _buffer_fail("replay buffer stopped: low disk space",
                         "Replay buffer stopped: low disk space")
    except OSError:
        pass


def _buffer_fail(log_message, user_message):
    """Stop the audio threads too; without video they would write forever."""
    _log(log_message)
    _notify(user_message)
    _buffer_stop_all()
    # A clip that was living off the buffer has no video source left; save
    # what it has instead of leaving the tray red with nothing recording.
    if _recording and _manual_segments is not None:
        _toggle()


def _bitrate_settled(current, wait=1.5):
    """Return the new bitrate once the slider has held it for `wait` seconds."""
    target = _video_bitrate()
    if target == current:
        return None
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if _buffer_stop.is_set():
            return None
        time.sleep(min(0.2, wait / 2))
        latest = _video_bitrate()
        if latest == current:
            return None
        if latest != target:
            target = latest
            end = time.monotonic() + wait
    return target


def _buffer_supervisor():
    # An unexpected error must not kill the supervisor while the audio
    # threads keep recording and the tray still says the buffer is on.
    global _buffer_proc
    try:
        _buffer_supervisor_loop()
    except Exception as e:
        _log(f"buffer supervisor failed: {e!r}")
        p = _buffer_proc
        if p is not None:
            try:
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(5)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait(5)
            except Exception:
                pass
        _buffer_proc = None
        _buffer_fail("buffer supervisor stopped unexpectedly",
                     "Replay buffer stopped - see recorder.log")


def _buffer_supervisor_loop():
    global _buffer_proc
    fails = 0
    pending_cut = None
    while not _buffer_stop.is_set():
        encoder = _encoder()
        fps = _capture_fps(encoder)
        mbps = _video_bitrate()
        prefix = f"buf_{int(time.time() * 1000)}_"
        cmd = [
            str(FFMPEG), "-hide_banner", "-loglevel", "warning", "-y",
            "-nostdin",
            "-f", "lavfi", "-i",
            # ddagrab duplicates frames on the GPU itself: frames keep
            # flowing on a static screen. The capture filter downloads them
            # so every encoder, including NVENC on hybrid GPUs, gets frames
            # on its own device.
            f"ddagrab=output_idx=0:framerate={fps}:dup_frames=true",
            *_capture_filter(encoder),
            *_video_args(mbps, encoder),
            # Keyframe every 2 s of media time, not every 60 frames: a
            # frame-count GOP ties the keyframe interval to the capture rate.
            *_keyframe_args(fps, SEGMENT_SECONDS, encoder),
            "-fps_mode", "cfr",
            "-f", "segment", "-segment_time", str(SEGMENT_SECONDS),
            "-segment_format", "matroska",
            "-reset_timestamps", "1",
            str(BUFFER_DIR / f"{prefix}%06d.mkv"),
        ]
        log = None
        try:
            log = open(BUFFER_DIR / "ffmpeg.log", "ab")
            _buffer_proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=log,
                creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as e:
            _buffer_fail(f"buffer ffmpeg could not start: {e!r}",
                         "Replay buffer could not start - see recorder.log")
            return
        finally:
            if log:
                log.close()  # the child keeps its own handle
        if pending_cut is not None:
            # End the cut at the new run's first frame, not merely at the
            # process start: ffmpeg needs a moment to produce it.
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    first = next(BUFFER_DIR.glob(prefix + "*.mkv"))
                except StopIteration:
                    first = None
                except OSError:
                    first = None
                if first is not None:
                    try:
                        if first.stat().st_size > 0:
                            break
                    except OSError:
                        pass
                if _buffer_proc.poll() is not None:
                    break
                time.sleep(0.05)
            _record_audio_cut(pending_cut, _audio_marks())
            pending_cut = None
        started = time.time()
        _log(f"buffer ffmpeg started at {fps} fps, {mbps} Mbps, {encoder}")
        changed = False
        while _buffer_proc.poll() is None and not _buffer_stop.is_set():
            time.sleep(1)
            _prune_buffer()
            if _bitrate_settled(mbps) is not None:
                changed = True
                break
        if _buffer_proc.poll() is None:
            _buffer_proc.terminate()
            try:
                _buffer_proc.wait(10)
            except subprocess.TimeoutExpired:
                _buffer_proc.kill()
                try:
                    _buffer_proc.wait(5)
                except Exception:
                    pass
        if _buffer_stop.is_set():
            break
        if changed:
            _log("video bitrate changed; restarting buffer")
            fails = 0
            pending_cut = _audio_marks()
            continue
        # A crash right after start is usually the screen being off/locked or
        # a fullscreen mode switch; keep retrying so the buffer comes back
        # instead of staying off until the next Alt+P.
        fails = fails + 1 if time.time() - started < 10 else 0
        _log(f"buffer ffmpeg exited ({_buffer_proc.returncode}), "
             f"retrying (fail {fails})")
        if fails in (1, 2, 5):
            _log_ffmpeg_tail(BUFFER_DIR / "ffmpeg.log", "buffer")
        if fails == 5:
            _notify("Replay buffer interrupted - retrying automatically")
        pending_cut = _audio_marks()
        if _buffer_stop.wait(2 if fails <= 1 else min(15, 2 ** min(fails, 4))):
            break
        _prune_buffer()


def _buffer_start():
    with _buffer_lock:
        return _buffer_start_locked()


def _buffer_start_locked():
    global _buffer_on, _buffer_thread, _buf_audio_thread, _mic_thread
    if _quitting or _save_lock.locked() or _buffer_on:
        return False
    for t in (_buffer_thread, _buf_audio_thread, _mic_thread):
        if t and t.is_alive():
            t.join(12)  # let the old ffmpeg exit before reusing the folder
    if any(t and t.is_alive()
           for t in (_buffer_thread, _buf_audio_thread, _mic_thread)):
        return False
    try:
        BUFFER_DIR.mkdir(parents=True, exist_ok=True)
        entries = list(BUFFER_DIR.iterdir())
    except OSError as e:
        _log(f"replay buffer did not start: {e!r}")
        _notify("Replay buffer could not start - see recorder.log")
        return False
    for p in entries:
        try:
            p.unlink()
        except OSError:
            pass
    _buffer_cuts.clear()
    _buffer_stop.clear()
    _buf_audio_stop.clear()
    _mic_stop.clear()
    _buffer_on = True
    _buffer_thread = threading.Thread(target=_buffer_supervisor, daemon=True)
    _buffer_thread.start()
    _buf_audio_thread = threading.Thread(target=_buffer_audio_loop, daemon=True)
    _buf_audio_thread.start()
    _mic_thread = threading.Thread(target=_mic_loop, daemon=True)
    _mic_thread.start()
    _log("replay buffer started")
    return True


def _buffer_stop_all():
    global _buffer_on
    _buffer_on = False
    _buffer_stop.set()
    _buf_audio_stop.set()
    _mic_stop.set()
    # wait so ffmpeg exits cleanly and no orphan keeps writing to disk
    if _buffer_thread and _buffer_thread is not threading.current_thread():
        _buffer_thread.join(15)
    if _buf_audio_thread and _buf_audio_thread is not threading.current_thread():
        _buf_audio_thread.join(5)
    if _mic_thread and _mic_thread is not threading.current_thread():
        _mic_thread.join(5)


_save_lock = threading.Lock()
_shot_lock = threading.Lock()
_recover_lock = threading.Lock()
_buffer_lock = threading.Lock()


def _recover_buffer():
    """Start the buffer after a stop; serialized so a double press is safe."""
    if _quitting:
        return
    if not _recover_lock.acquire(blocking=False):
        _notify("Replay buffer is starting - try Alt+P again shortly")
        return
    try:
        if _recording:
            # Starting the buffer would launch a second encoder, loopback
            # capture and mic loop beside the direct recording.
            _notify("Stop the recording before changing the buffer")
        elif _save_lock.locked():
            _notify("A replay save is already running")
        elif _buffer_start():
            _notify("Replay buffer was off - starting it now. "
                    "Try Alt+P again shortly.")
        else:
            _notify("Replay buffer is still stopping - try Alt+P again")
    finally:
        _recover_lock.release()


def _buffer_save(icon=None, item=None):
    if _quitting:
        return
    # Never run this on the hotkey thread: a long save takes 10-20 s, and
    # before this any exception there killed Alt+G/Alt+P for good.
    threading.Thread(target=_save_replay, daemon=True).start()


def _concat_line(path):
    """Quote a path for ffmpeg's concat demuxer; a raw quote would inject."""
    return "file '" + path.as_posix().replace("'", "'\\''") + "'"


def _segment_run(path):
    """Name prefix shared by the segments of one ffmpeg run."""
    return path.name.rsplit("_", 1)[0]


def _segment_durations(chosen):
    """Real segment lengths; only the last segment of a run can be short.

    A bitrate change or crash kills ffmpeg between rotations, so that run's
    final segment is shorter than SEGMENT_SECONDS. Declaring 2 s for it
    leaves a gap in the video and shifts every later frame out of sync.
    """
    durations = []
    for i, p in enumerate(chosen):
        nxt = chosen[i + 1] if i + 1 < len(chosen) else None
        if nxt is not None and _segment_run(p) == _segment_run(nxt):
            durations.append(float(SEGMENT_SECONDS))
        else:
            durations.append(_probe_duration(p) or float(SEGMENT_SECONDS))
    return durations


def _concat_lines(chosen, listfile, durations=None):
    # File ctimes drift by tens of ms, and using those deltas as the
    # concat durations crams boundary frames onto the same timestamp
    # (visible judder every 2 s), so declare the measured segment length.
    if durations is None:
        durations = _segment_durations(chosen)
    lines = []
    for p, dur in zip(chosen, durations):
        lines += [_concat_line(p), f"duration {dur:.6f}"]
    listfile.write_text("\n".join(lines), encoding="utf-8")


def _concat_only(chosen, listfile, out):
    """Copy buffer segments into one Matroska, without audio."""
    try:
        _concat_lines(chosen, listfile)
        r = subprocess.run(
            [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
             "-f", "concat", "-safe", "0", "-i", str(listfile),
             "-c", "copy", str(out)],
            check=False, creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=CONCAT_TIMEOUT)
        ok = (r.returncode == 0 and out.exists()
              and out.stat().st_size > 0)
        if not ok:
            out.unlink(missing_ok=True)
        return ok
    except (OSError, subprocess.TimeoutExpired):
        try:
            out.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def _mux_buffer_segments(chosen, listfile, part):
    """Mux buffer segments and their audio straight into `part`.

    Segments inside one ffmpeg run are SEGMENT_SECONDS long, so only the
    last segment of each run needs probing. Returns the duration, or 0 on
    failure.
    """
    parts = list(chosen)
    while parts:
        durations = _segment_durations(parts)
        dur = sum(durations)
        cuts = tuple(_buffer_cuts)
        # The segment mtime trails its last frame by the encoder queue.
        # Add that lag back or the audio plays early.
        try:
            end_time = parts[-1].stat().st_mtime + REPLAY_MTIME_LAG
        except OSError:
            # The newest segment vanished; the retry below drops it.
            if len(parts) == 1:
                return 0
            parts = parts[:-1]
            continue
        wav = _buffer_audio_tail(dur, end_time, cuts=cuts)
        mic = None
        try:
            mic = _mic_tail(dur, end_time, cuts=cuts)
            _concat_lines(parts, listfile, durations)
            cmd = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
                   "-f", "concat", "-safe", "0", "-i", str(listfile)]
            ain, amap = _audio_args(wav, mic)
            cmd += ain + amap
            if ain:
                cmd += ["-c:a", "aac", "-b:a", "192k", "-ac", "2",
                        "-shortest"]
            cmd += ["-c:v", "copy", "-tag:v", "hvc1",
                    "-fps_mode", "passthrough", "-movflags", "+faststart",
                    str(part)]
            try:
                r = subprocess.run(
                    cmd, check=False,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    timeout=MUX_TIMEOUT)
            except subprocess.TimeoutExpired:
                _log("buffer mux timed out")
                return 0
            if r.returncode == 0:
                return dur
        finally:
            for p in (wav, mic):
                try:
                    if p:
                        p.unlink(missing_ok=True)
                except OSError:
                    pass
        if len(parts) == 1:
            break
        # The newest segment may still be in flight; retry without it.
        parts = parts[:-1]
    return 0


def _save_replay():
    if _quitting:
        return
    if not _buffer_on:
        # A stopped buffer used to dead-end Alt+P with "Replay buffer is off".
        # Start it again so the hotkey recovers after a sleep/encoder reset.
        _log("replay save: buffer off; starting it")
        _recover_buffer()
        return
    if not _save_lock.acquire(blocking=False):
        _log("replay save skipped: already running")
        _notify("A replay save is already running")
        return
    listfile = part = None
    try:
        if _quitting:
            return
        if not _buffer_on:
            _log("replay save skipped: buffer off")
            _notify("Replay buffer is off - try Alt+P again")
            return
        try:
            REPLAY_DIR.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            _log(f"replay save failed: {e!r}")
            _notify("Replay save failed - see recorder.log")
            return
        segs = _closed_segments()
        # A segment pruned from under us must not fail the whole save; the
        # ones that are still on disk are enough for a replay. Capture each
        # stat once so the newest cannot vanish before the age check.
        existing = []
        for p in segs:
            try:
                existing.append((p, p.stat()))
            except OSError:
                pass
        # An open segment's mtime keeps moving while concat reads it, which
        # made one replay play ~0.1 s late. Use only finished segments.
        if existing and time.time() - existing[-1][1].st_mtime < 0.3:
            existing = existing[:-1]
        chosen = existing[-_save_segments():]
        if not chosen:
            _log("replay save skipped: no segments yet")
            _notify("Buffer still filling - try again shortly")
            return
        chosen_paths = [p for p, _ in chosen]
        _log(f"replay save: {len(chosen)} segments, newest {chosen[-1][0].name}, "
             f"age {time.time() - chosen[-1][1].st_mtime:.1f}s")
        # Leave room for the MP4 plus a copy's worth of headroom: filling the
        # disk mid-save leaves a broken clip in the replay folder.
        need = sum(st.st_size for _, st in chosen) * 2 + 2 * 2**30
        try:
            free = shutil.disk_usage(OUT_DIR).free
            if free < need:
                _log(f"replay save skipped: {free / 2**30:.1f} GB free, "
                     f"{need / 2**30:.1f} GB needed")
                _notify("Not enough disk space to save this replay")
                return
        except OSError:
            pass
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        out = REPLAY_DIR / f"{stamp}_replay.mp4"
        part = out.with_name(out.stem + ".part.mp4")
        n = 2
        while (out.exists() or part.exists()
               or out.with_suffix(".mkv").exists()):
            out = REPLAY_DIR / f"{stamp}_replay_{n}.mp4"
            part = out.with_name(out.stem + ".part.mp4")
            n += 1
        # Mux beside the final name, then rename, so the library shows the
        # replay the moment it is complete instead of hiding it for 2 s.
        try:
            part.touch()  # show the "Saving…" row before the concat/mux
        except OSError:
            pass  # the mux will report the real failure
        listfile = BUFFER_DIR / f"list_{stamp}.txt"
        _notify("Saving last minutes...")
        dur = _mux_buffer_segments(chosen_paths, listfile, part)
        if dur:
            try:
                os.replace(part, out)
            except OSError as e:
                # A player or scanner holding the target must not lose the
                # finished replay; keep it as the .mkv fallback.
                _log(f"replay rename failed: {e!r}")
                if _concat_only(chosen_paths, listfile, out.with_suffix(".mkv")):
                    _log(f"replay kept as {out.stem}.mkv")
                    _notify("Saved as .mkv (rename failed)")
                    _auto_send(out.with_suffix(".mkv"))
                else:
                    _log("replay save failed: rename failed")
                    _notify("Replay save failed - see recorder.log")
            else:
                _log(f"replay saved: {out.name} ({dur:.0f}s)")
                _notify(f"Saved {out.name}")
                _auto_send(out)
        else:
            _log("replay save failed: concat or mux")
            _notify("Replay save failed - see recorder.log")
    except Exception as e:
        _log(f"replay save failed: {e!r}")
        _notify("Replay save failed - see recorder.log")
    finally:
        try:
            for p in (listfile, part):
                if p:
                    try:
                        p.unlink(missing_ok=True)
                    except OSError:
                        pass  # a scanner still holds it; fail the save, not the thread
        finally:
            _save_lock.release()


def _wait_for_save():
    """Quit must not leave a save running or a .part.mp4 behind."""
    with _save_lock:
        pass
    for folder in (REPLAY_DIR, RECORD_DIR):
        for part in folder.glob("*.part.mp4"):
            if "_trim" in part.name:
                continue  # a Studio trim is still encoding; not ours to delete
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass


def _screenshot(icon=None, item=None):
    # ffmpeg takes a moment; keep the hotkey loop free.
    threading.Thread(target=_take_screenshot, daemon=True).start()


def _take_screenshot():
    if _quitting or not _shot_lock.acquire(blocking=False):
        if not _quitting:
            # Two captures in the same second used to fight over one temp name.
            _notify("Screenshot already in progress")
        return
    try:
        if _quitting:
            return
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        # A cleanup tool can remove the folder while the engine runs; ffmpeg
        # would then fail with nowhere to write.
        try:
            SHOT_DIR.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            _log(f"screenshot failed: {e!r}")
            _notify("Screenshot failed - see recorder.log")
            return
        out = SHOT_DIR / f"{stamp}_screenshot.png"
        tmp = out.with_name(out.stem + ".part.png")
        n = 2
        while out.exists() or tmp.exists():
            out = SHOT_DIR / f"{stamp}_screenshot_{n}.png"
            tmp = out.with_name(out.stem + ".part.png")
            n += 1
        # Write beside the final name, then rename, so the library never shows
        # a half-written PNG. Desktop Duplication allows only one client per
        # output, so while Fragloop itself is capturing use GDI instead; when
        # idle try the GPU first and fall back to GDI if another app holds it.
        ddagrab = [
            str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
            # A fast input rate makes the first frame ready at once.
            "-f", "lavfi", "-i", "ddagrab=output_idx=0:framerate=60",
            "-vf", "hwdownload,format=bgra", "-frames:v", "1", str(tmp),
        ]
        gdigrab = [
            str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
            "-f", "gdigrab", "-framerate", "60", "-draw_mouse", "1",
            "-i", "desktop", "-frames:v", "1", str(tmp),
        ]
        commands = [gdigrab] if (_buffer_on or _recording) else [
            ddagrab, gdigrab]
        captured = False
        failures = []
        try:
            for cmd in commands:
                try:
                    r = subprocess.run(
                        cmd, check=False,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        timeout=SHOT_TIMEOUT)
                except Exception as e:
                    failures.append(repr(e))
                    continue
                if r.returncode == 0:
                    try:
                        size = tmp.stat().st_size
                    except FileNotFoundError:
                        size = 0
                    except OSError:
                        # A scanner can lock the fresh file; keep the capture.
                        size = 1
                    if size > 0:
                        captured = True
                        # One locked name (a scanner holding the file) must not
                        # throw away a capture that is already on disk.
                        target = out
                        while True:
                            if not target.exists():
                                try:
                                    os.replace(tmp, target)
                                    break
                                except OSError:
                                    pass
                            if n > 20:
                                raise OSError(
                                    f"screenshot rename failed: {target}")
                            target = SHOT_DIR / f"{stamp}_screenshot_{n}.png"
                            n += 1
                        _log(f"screenshot saved: {target.name}")
                        _notify(f"Screenshot saved: {target.name}")
                        _auto_send(target)
                        return
                    failures.append("empty capture")
                else:
                    failures.append(f"exit {r.returncode}")
            _log(f"screenshot failed ({', '.join(failures)})")
        except Exception as e:
            _log(f"screenshot failed: {e!r}")
        if not captured:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass  # a scanner still holds it; the next capture gets a new name
        _notify("Screenshot failed - see recorder.log")
    finally:
        _shot_lock.release()


def _toggle_buffer(icon=None, item=None):
    if _recording:
        _notify("Stop the recording before changing the buffer")
        return
    if _buffer_on:
        _buffer_stop_all()
        _notify("Replay buffer off")
    elif _save_lock.locked():
        _notify("Replay save in progress - try again")
    elif _buffer_start():
        _notify("Replay buffer on")
    elif _buffer_on:
        _notify("Replay buffer on")
    elif any(t and t.is_alive()
             for t in (_buffer_thread, _buf_audio_thread, _mic_thread)):
        _notify("Replay buffer is still stopping - try again")
    # Otherwise _buffer_start already reported why it could not start.


def _toggle_mic(icon=None, item=None):
    on = _mic_setting() is not None
    _set_setting("mic_enabled", "false" if on else "true")
    _notify("Microphone off" if on else "Microphone on")


def _recording_path(stamp):
    """A name that will not replace an existing clip or its temp file."""
    out = RECORD_DIR / f"{stamp}.mp4"
    n = 2
    while (out.exists() or out.with_suffix(".mkv").exists()
           or out.with_name(out.stem + ".part.mp4").exists()):
        out = RECORD_DIR / f"{stamp}_{n}.mp4"
        n += 1
    return out


def _has_room(folder, need):
    """True when free space is unknown; only a known shortage blocks a save."""
    try:
        return shutil.disk_usage(folder).free >= need
    except OSError:
        return True


def _start():
    global _proc, _recording, _final, _video, _wav, _audio_thread
    global _audio_ok, _audio_from_buffer, _mic_from_buffer, _mic_manual
    global _mic_thread, _video_started, _manual_audio_keep
    global _manual_video_keep, _manual_segments, _manual_first
    global _audio_started, _audio_device_name
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    try:
        BUFFER_DIR.mkdir(parents=True, exist_ok=True)
        # The folders are made at startup too, but a cleanup tool can remove them
        # while the engine runs and then ffmpeg has nowhere to write.
        RECORD_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        _log(f"recording did not start: {e!r}")
        _notify("Recording could not start - see recorder.log")
        return
    if not _has_room(RECORD_DIR, RECORD_MIN_FREE):
        _log("recording not started: low disk space")
        _notify("Not enough disk space to start recording")
        return
    _final = _recording_path(stamp)
    _wav = BUFFER_DIR / f"{stamp}.wav"
    _manual_video_keep = False
    _manual_segments = None
    _manual_first = None
    _manual_audio_keep = False
    # A live buffer owns the display's only Desktop Duplication session.
    # Wait briefly for its first segment instead of launching a second ddagrab
    # (which would collide with the buffer's ffmpeg and save nothing).
    segs = _closed_segments() if _buffer_on else []
    if (_buffer_on and not segs and _buffer_thread
            and _buffer_thread.is_alive()):
        deadline = time.monotonic() + BUFFER_START_WAIT
        while (time.monotonic() < deadline and _buffer_on
               and not _buffer_stop.is_set() and not _quitting):
            time.sleep(0.1)
            segs = _closed_segments()
            if segs:
                break
    if _buffer_on and not segs:
        _log("recording did not start: replay buffer has no segments yet")
        _notify("Recording could not start - replay buffer is still starting")
        return
    # Windows rejects a second loopback capture, so reuse the buffer's audio
    _audio_from_buffer = bool(_buffer_on and _buf_audio_thread
                              and _buf_audio_thread.is_alive())
    _mic_from_buffer = bool(_buffer_on and _mic_thread
                            and _mic_thread.is_alive())
    # A manual clip can outlive the 12-chunk (~1 h) audio window; keep every
    # chunk it may need until its tail is built.
    _manual_audio_keep = _audio_from_buffer or _mic_from_buffer
    mic_on = _mic_setting() is not None
    _mic_manual = bool(mic_on and not _mic_from_buffer)
    if _mic_manual:
        _mic_ready.clear()
        _mic_stop.clear()
        _mic_thread = threading.Thread(target=_mic_loop, daemon=True)
        _mic_thread.start()
        _mic_ready.wait(2)
    _audio_ok = _audio_from_buffer or mic_on
    if segs:
        # Reuse the buffer's encoder. A second 10-bit HEVC encode
        # beside the buffer is what made clips and the game choppy.
        _manual_video_keep = True
        _manual_segments = set(segs)
        _manual_first = segs[-1]  # up to one segment of pre-roll
        _proc = None
        _video = None
        _video_started = time.time()
        _recording = True
        _log(f"recording started from buffer: {_final.name}")
        if _icon:
            _icon.icon = _icon_image("red")
            _icon.title = f"Recording - {_final.name}"
        _notify(f"Recording -> {_final.name}"
                + ("" if _audio_ok else " (NO AUDIO)"))
        return
    encoder = _encoder()
    fps = _capture_fps(encoder)
    mbps = _video_bitrate()
    # Keep in-progress files out of the library folders: Studio would
    # otherwise show a growing clip and rebuild its thumbnail every 2 s.
    _video = BUFFER_DIR / f"{stamp}.video.mkv"
    _audio_started = 0.0
    _audio_device_name = ""
    _audio_ready.clear()
    _audio_stop.clear()
    if not _audio_from_buffer:
        _audio_thread = threading.Thread(target=_audio_loop, daemon=True)
        _audio_thread.start()
        _audio_ready.wait(3)
    cmd = [
        str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i",
        # Same pipeline as the replay buffer; see _buffer_supervisor.
        f"ddagrab=output_idx=0:framerate={fps}:dup_frames=true",
        *_capture_filter(encoder),
        *_video_args(mbps, encoder),
        *_keyframe_args(fps, 2, encoder),
        "-fps_mode", "cfr",
        "-f", "matroska", str(_video),
    ]
    log = None
    try:
        log = open(BUFFER_DIR / "manual_ffmpeg.log", "wb")
        _proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                 stdout=subprocess.DEVNULL, stderr=log,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError as e:
        # The capture threads are already running; stop the ones this start
        # owned so they do not record into a clip that never opened.
        if not _audio_from_buffer:
            _audio_stop.set()
            if _audio_thread:
                _audio_thread.join(5)
        if _mic_manual:
            _mic_stop.set()
            if _mic_thread:
                _mic_thread.join(3)
        _manual_audio_keep = False
        try:
            _wav.unlink(missing_ok=True)
        except OSError:
            pass
        _log(f"recording did not start: {e}")
        _notify("Recording could not start")
        return
    finally:
        if log:
            log.close()
    _video_started = time.time()
    _log(f"recording started: {_final.name} at {fps} fps, {mbps} Mbps, "
         f"{encoder}")
    _recording = True
    threading.Thread(target=_watch_recording, args=(_proc,), daemon=True).start()
    if _icon:
        _icon.icon = _icon_image("red")
        _icon.title = f"Recording - {_final.name}"
    _notify(f"Recording -> {_final.name}" + ("" if _audio_ok else " (NO AUDIO)"))


def _watch_recording(p):
    # ffmpeg can exit mid-recording (second NVENC session refused, disk full,
    # driver reset). Without this the tray stayed red and the clip was lost.
    while _recording and _proc is p:
        time.sleep(1)
        rc = p.poll()
        if rc is not None:
            # _stop may have finished during the sleep above; only a real
            # early exit should be reported (and finalized).
            if not _recording or _proc is not p:
                return
            _log(f"recording ffmpeg exited early ({rc})")
            _log_ffmpeg_tail(BUFFER_DIR / "manual_ffmpeg.log", "recording")
            _notify("Recording stopped unexpectedly - saving what was written")
            _toggle()
            return


def _manual_end_time(video, dur, started):
    """Wall time of the clip's last frame, not the file's close time."""
    if started:
        return started + dur + MANUAL_START_LAG
    try:
        return video.stat().st_mtime + MANUAL_START_LAG
    except OSError:
        return time.time() + MANUAL_START_LAG


def _manual_audio_skip(started, audio_started, device):
    """Audio to drop so a direct clip's WAV starts with its first frame."""
    if not started or not audio_started:
        return 0.0
    lag = next((v for k, v in MANUAL_LOOPBACK_LAG_BY_DEVICE.items()
                if k in device), 0.0)
    return max(0.0, started + MANUAL_START_LAG - audio_started + lag)


def _save_buffer_recording():
    """Save a manual clip from the buffer's already-encoded segments."""
    # The newest segment is still open. Wait for its 2 s rotation so the
    # clip reaches the stop press instead of ending a segment early.
    before = len(_closed_segments())
    deadline = time.monotonic() + SEGMENT_SECONDS + 2
    while time.monotonic() < deadline and len(_closed_segments()) <= before:
        time.sleep(0.1)
    segs = _closed_segments()
    if len(segs) > before:
        segs = segs[:-1]  # the rotation left a new segment open
    chosen = _clip_segments(segs, _manual_segments, _manual_first)
    if not chosen:
        _log("recording save skipped: no buffer segments")
        _notify("Nothing recorded - see recorder.log")
        return
    _log(f"recording save: {len(chosen)} segments, newest {chosen[-1].name}")
    part = _final.with_name(_final.stem + ".part.mp4")
    try:
        part.touch()  # show the "Saving…" row before the concat/mux
    except OSError:
        pass  # the mux will report the real failure
    listfile = BUFFER_DIR / f"list_{_final.stem}.txt"
    try:
        dur = _mux_buffer_segments(chosen, listfile, part)
        if dur:
            try:
                os.replace(part, _final)
            except OSError as e:
                # A player or scanner holding the target must not lose the
                # finished clip; keep it as the .mkv fallback.
                _log(f"recording rename failed: {e!r}")
                if _concat_only(chosen, listfile,
                                _final.with_suffix(".mkv")):
                    _log(f"recording kept as {_final.stem}.mkv")
                    _notify("Saved as .mkv (rename failed)")
                    _auto_send(_final.with_suffix(".mkv"))
                else:
                    _log("recording save failed: rename failed")
                    _notify("Recording save failed - see recorder.log")
            else:
                _log(f"recording saved: {_final.name} ({dur:.0f}s)")
                _notify(f"Saved {_final.name}")
                _auto_send(_final)
        elif _concat_only(chosen, listfile, _final.with_suffix(".mkv")):
            # Keep an hour of video even when the audio mux fails.
            _log(f"recording mux failed; kept {_final.stem}.mkv")
            _notify("Saved as .mkv (mux failed)")
            _auto_send(_final.with_suffix(".mkv"))
        else:
            _log("recording save failed: concat failed")
            _notify("Recording save failed - see recorder.log")
    except Exception as e:
        _log(f"recording save failed: {e!r}")
        _notify("Recording save failed - see recorder.log")
    finally:
        for p in (listfile, part):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass


def _stop():
    # The save below reads segments, the list file and the WAV tail out of
    # BUFFER_DIR. A buffer restart deletes that folder, and only checks
    # _save_lock, so keeping the save in it makes the stop atomic.
    with _save_lock:
        _stop_locked()


def _stop_locked():
    global _proc, _recording, _wav, _audio_ok
    global _manual_audio_keep, _manual_video_keep
    global _manual_segments, _manual_first
    p, _proc, _recording = _proc, None, False
    _audio_stop.set()
    if _audio_thread:
        _audio_thread.join(5)
    # Anchor the audio before asking ffmpeg to quit: finalizing the file can
    # take a second, and using the time *after* that made audio play late.
    if p and p.poll() is None:
        try:
            p.stdin.write(b"q")
            p.stdin.flush()
            p.wait(timeout=STOP_TIMEOUT)
        except Exception:
            try:
                p.kill()
            except OSError:
                pass
            try:
                p.wait(timeout=STOP_TIMEOUT)
            except Exception:
                pass
    # Stop the manual mic only after ffmpeg flushed its queue, so the mic
    # covers the same last frames as the video instead of ending early.
    if _mic_manual:
        _mic_stop.set()
        if _mic_thread:
            _mic_thread.join(3)
    if _icon:
        _icon.icon = _icon_image("gray")
        _icon.title = "Fragloop - Alt+G"
    if _manual_segments is not None:
        try:
            _save_buffer_recording()
        finally:
            _manual_segments = None
            _manual_first = None
            _manual_video_keep = False
            _manual_audio_keep = False
        return
    try:
        has_video = (_video and _video.exists()
                     and _video.stat().st_size)
    except OSError:
        has_video = False
    if not has_video:
        _manual_audio_keep = False
        _notify("Nothing recorded - see recorder.log")
        return
    try:
        RECORD_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        _manual_audio_keep = False
        _log(f"recording save failed: {e!r}")
        _notify("Recording save failed - see recorder.log")
        return
    mic = None
    if _audio_from_buffer or _mic_from_buffer or _mic_manual:
        vdur = _probe_duration(_video)
        # Anchor to when the first frame was captured, not when ffmpeg
        # closed the file: a long file's close can take seconds, and using
        # it shifted the whole audio track early.
        end_time = _manual_end_time(_video, vdur, _video_started)
        try:
            if _audio_from_buffer:
                _wav = (_buffer_audio_tail(vdur, end_time, manual=True)
                        if vdur > 1 else None)
                _audio_ok = _wav is not None
            if vdur > 1 and (_mic_from_buffer or _mic_manual):
                mic = _mic_tail(vdur, end_time, manual=True)
            if _mic_manual:
                for pcm in BUFFER_DIR.glob("mic_*.pcm"):
                    try:
                        pcm.unlink(missing_ok=True)
                    except OSError:
                        pass
        except Exception as e:
            _log(f"recording audio tail failed: {e!r}")
            _notify("Recording audio failed - saving video only")
            _wav = None
            _audio_ok = False
            mic = None
        finally:
            _manual_audio_keep = False
    # Mux beside the final name, then rename, so the clip appears the moment
    # it is complete instead of being hidden as a fresh file.
    part = _final.with_name(_final.stem + ".part.mp4")
    try:
        part.touch()  # show the "Saving…" row before the mux
    except OSError:
        pass  # the mux will report the real failure
    cmd = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
           "-i", str(_video)]
    try:
        loop = (_wav if _wav and _wav.exists()
                and _wav.stat().st_size > 44 else None)
    except OSError:
        loop = None
    ain, amap = _audio_args(loop, mic)
    skip = (_manual_audio_skip(_video_started, _audio_started,
                               _audio_device_name)
            if loop and not _audio_from_buffer else 0.0)
    if skip and ain:
        ain = ["-ss", f"{skip:.3f}"] + ain
    cmd += ain + amap
    if ain:
        cmd += ["-c:a", "aac", "-b:a", "192k", "-ac", "2", "-shortest"]
    cmd += ["-c:v", "copy", "-tag:v", "hvc1", "-fps_mode", "passthrough",
            "-movflags", "+faststart",
            str(part)]
    try:
        r = subprocess.run(cmd, check=False,
                           creationflags=subprocess.CREATE_NO_WINDOW,
                           timeout=MUX_TIMEOUT)
        rc = r.returncode
    except subprocess.TimeoutExpired:
        rc = "timeout"
    if rc == 0:
        try:
            os.replace(part, _final)
        except OSError as e:
            # A player or scanner holding the target must not lose the clip;
            # keep the raw video and use the .mkv fallback below.
            _log(f"recording rename failed: {e!r}")
            rc = "rename"
        else:
            try:
                _video.unlink(missing_ok=True)
            except OSError:
                pass  # the MP4 is safe; the raw file is pruned later
            for tmp in (_wav, mic):
                try:
                    if tmp:
                        tmp.unlink(missing_ok=True)
                except OSError:
                    pass  # still held by the audio thread; harmless leftover
            _log(f"recording saved: {_final.name}")
            _notify(f"Saved {_final.name}")
            _auto_send(_final)
            return
    _log(f"recording mux failed ({rc})")
    try:
        part.unlink(missing_ok=True)
        _final.unlink(missing_ok=True)
        # The fallback keeps the video; the tail wavs would otherwise sit in
        # the buffer folder until a prune hours later.
        for tmp in (_wav, mic):
            try:
                if tmp:
                    tmp.unlink(missing_ok=True)
            except OSError:
                pass  # still held by the audio thread; pruned later
        fallback = _final.with_suffix(".mkv")
        _video.rename(fallback)
    except OSError as e:
        _log(f"recording fallback failed: {e!r}")
        _notify("Recording save failed - see recorder.log")
    else:
        _notify(f"Saved as {fallback.name} (mux failed)")
        _auto_send(fallback)


def _toggle(icon=None, item=None):
    # A stop waits up to 15 s for ffmpeg to close. Run it off the caller's
    # thread so the hotkey message loop keeps pumping; otherwise presses queue
    # up and replay as a burst of start/stop toggles once the stop finishes.
    if not _lock.acquire(blocking=False):
        _log("toggle ignored: previous start/stop still running")
        _notify("Recorder is busy - try again")
        return

    def run():
        try:
            if _quitting:
                return
            _stop() if _recording else _start()
        except Exception as e:
            _log(f"toggle failed: {e!r}")
        finally:
            _lock.release()

    threading.Thread(target=run, daemon=True).start()


def _hotkey_loop():
    user32 = ctypes.windll.user32
    keys = [("Alt+G", HOTKEY_MODS, HOTKEY_VK),
            ("Ctrl+Alt+G", 0x0002 | HOTKEY_MODS, HOTKEY_VK),
            ("Alt+P", HOTKEY_MODS, 0x50),
            ("Ctrl+Alt+P", 0x0002 | HOTKEY_MODS, 0x50),
            ("Alt+F", HOTKEY_MODS, SHOT_VK),
            ("Ctrl+Alt+F", 0x0002 | HOTKEY_MODS, SHOT_VK)]
    ok = False
    for i, (name, mods, vk) in enumerate(keys, start=1):
        if user32.RegisterHotKey(None, i, mods, vk):
            _log(f"hotkey {name} registered")
            ok = True
        else:
            _log(f"hotkey {name} NOT registered - taken by another app")
    if not ok:
        _notify("Hotkeys taken by another app - close it or edit HOTKEY_VK")
        return
    msg = ctypes.wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if msg.message == 0x0312:  # WM_HOTKEY
            hid = int(msg.wParam)
            try:
                _log(f"hotkey {hid} pressed")
                if hid >= 5:
                    _screenshot()
                elif hid >= 3:
                    _buffer_save()
                else:
                    _toggle()
            except Exception as e:
                # A broken action must never take the hotkey loop down with it.
                _log(f"hotkey action failed: {e!r}")


def _on_session_end(wparam, lparam):
    if wparam and not _quitting:
        _log("Windows session ending; stopping the engine")
        threading.Thread(target=_quit, daemon=True).start()
    return 0


def _install_shutdown_handlers(icon):
    # pystray 0.19.5's window proc returns 0 for unhandled messages, so it
    # vetoes WM_QUERYENDSESSION and Windows waits on the "apps are blocking
    # shutdown" screen. Allow the query, then clean up once Windows confirms.
    icon._message_handlers[0x0011] = lambda w, l: 1   # WM_QUERYENDSESSION
    icon._message_handlers[0x0016] = _on_session_end  # WM_ENDSESSION


def _quit(icon=None, item=None):
    global _quitting
    _quitting = True
    # A screenshot's ffmpeg runs outside _lock; wait it out so quit does not
    # leave a .part.png or orphan process behind.
    with _shot_lock:
        pass
    # Wait for an in-flight start/stop so quitting cannot leave an orphan
    # ffmpeg writing after the engine exits.
    with _lock:
        if _recording:
            _stop()
    _buffer_stop_all()
    _wait_for_save()
    _icon.stop()


def _open_folder(icon=None, item=None):
    try:
        os.startfile(str(OUT_DIR))
    except OSError as e:
        _log(f"could not open folder: {e!r}")


def _open_log(icon=None, item=None):
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        LOG.touch(exist_ok=True)
        os.startfile(LOG)
    except OSError as e:
        _log(f"could not open log: {e!r}")
        _notify("Could not open recorder.log")


def main():
    global _icon
    if (ctypes.windll.kernel32.CreateMutexW(None, False, "FragloopTray")
            and ctypes.windll.kernel32.GetLastError() == 183):  # already running
        return
    _icon = pystray.Icon(
        "Fragloop",
        _icon_image("gray"),
        "Fragloop - Alt+G",
        pystray.Menu(
            pystray.MenuItem("Start / stop (Alt+G)", _toggle, default=True),
            pystray.MenuItem("Save replay now (Alt+P)", _buffer_save),
            pystray.MenuItem("Take screenshot (Alt+F)", _screenshot),
            pystray.MenuItem("Replay buffer on/off", _toggle_buffer,
                             checked=lambda item: _buffer_on),
            pystray.MenuItem("Microphone on/off", _toggle_mic,
                             checked=lambda item: _mic_setting() is not None),
            pystray.MenuItem("Open Fragloop folder", _open_folder),
            pystray.MenuItem("Open recorder log", _open_log),
            pystray.MenuItem("Quit", _quit),
        ),
    )
    _install_shutdown_handlers(_icon)
    threading.Thread(target=_hotkey_loop, daemon=True).start()
    _buffer_start()
    _icon.run()


if __name__ == "__main__":
    main()
