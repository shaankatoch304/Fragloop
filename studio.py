"""Fragloop Studio - the window.

Shows what the recorder saved in Videos\\Fragloop, plus older clips left in
Videos\\Captures. Double-click a clip to play it.
"""
import ctypes
import math
import os
import queue
import random
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import (QByteArray, QEasingCurve, QEvent,
                            QFileSystemWatcher, QObject, QPointF, QRectF,
                            QSettings, QSize, Signal, Qt, QTimer,
                            QVariantAnimation)
from PySide6.QtGui import (QColor, QCursor, QIcon, QImage, QImageReader,
                           QKeySequence, QPainter, QPainterPath, QPen, QPixmap,
                           QShortcut)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
                               QFrame, QGraphicsOpacityEffect, QHBoxLayout,
                               QLabel, QListWidget, QListWidgetItem,
                               QMainWindow, QMenu, QMessageBox, QPushButton,
                               QScrollArea, QSizePolicy, QSlider, QStackedWidget,
                               QVBoxLayout, QWidget)

APP_DIR = (Path(sys.executable).resolve().parent
           if getattr(sys, "frozen", False) else Path(__file__).resolve().parent)
FFMPEG = APP_DIR / "ffmpeg.exe"
FFPROBE = APP_DIR / "ffprobe.exe"
OUT_DIR = Path(os.environ["USERPROFILE"]) / "Videos" / "Fragloop"
SHOT_DIR = OUT_DIR / "Screenshots"
REPLAY_DIR = OUT_DIR / "Replay Buffer"
RECORD_DIR = OUT_DIR / "Recordings"
LEGACY_DIR = Path(os.environ["USERPROFILE"]) / "Videos" / "Captures"
CAPTURE_DIRS = (SHOT_DIR, REPLAY_DIR, RECORD_DIR, LEGACY_DIR)
THUMB_DIR = Path(os.environ["LOCALAPPDATA"]) / "Fragloop" / "thumbs"
BUFFER_DIR = Path(os.environ["LOCALAPPDATA"]) / "Fragloop" / "buffer"

THUMB_W, THUMB_H = 148, 84
STRIP_FRAMES = 12
STRIP_WIDTH = 260
APP_VERSION = "0.4.3"
BITRATE_MIN, BITRATE_MAX = 20, 200
AUDIO_MBPS = 0.192
PROBE_TIMEOUT = 10          # seconds; a crafted file must not hang the window
MAX_IMAGE_BYTES = 128 * 2**20
MAX_IMAGE_PIXELS = 40_000_000
PART_MAX_AGE = 30 * 60      # hide a .part left behind by a crashed save

QSS = """
QMainWindow { background: transparent; }
QWidget#root {
    background: rgba(11, 13, 17, 0.95);
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: 18px;
}
QLabel#title { color: #eef1f6; font-family: "Segoe UI"; font-size: 21px; font-weight: 600; }
QLabel#count { color: #6f7789; font-family: "Segoe UI"; font-size: 11px; }
QFrame#divider { background: #1a1f28; border: none; }
QPushButton#winbtn, QPushButton#winbtnClose {
    color: #8a93a6; background: transparent; border: none;
    border-radius: 10px; font-family: "Segoe UI"; font-size: 18px;
}
QPushButton#winbtn:hover { background: #1a1f29; color: #eef1f6; }
QPushButton#winbtnClose:hover { background: #3a1a20; color: #ff8a95; }
QWidget#prefs {
    background: #0b0d11; border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 18px;
}
QLabel#prefsTitle { color: #eef1f6; font-family: "Segoe UI"; font-size: 15px; font-weight: 600; }
QLabel#pageTitle { color: #eef1f6; font-family: "Segoe UI"; font-size: 19px; font-weight: 600; }
QLabel#section { color: #6f7789; font-family: "Segoe UI"; font-size: 11px; font-weight: 600; }
QLabel#rowLabel { color: #c3cad8; font-family: "Segoe UI"; font-size: 12px; }
QLabel#rowValue { color: #6f7789; font-family: "Segoe UI"; font-size: 11px; }
QLabel#keycap {
    color: #c3cad8; background: #14181f; border: 1px solid #222835;
    border-radius: 7px; padding: 3px 8px;
    font-family: "Consolas"; font-size: 11px;
}
QLabel#path { color: #79829a; font-family: "Segoe UI"; font-size: 11px; }
QLabel#aboutName { color: #eef1f6; font-family: "Segoe UI"; font-size: 20px; font-weight: 600; }
QLabel#aboutText { color: #aab2c4; font-family: "Segoe UI"; font-size: 12px; }
QListWidget#nav {
    background: transparent; border: none;
    font-family: "Segoe UI"; font-size: 12px; outline: none;
}
QListWidget#nav::item { color: #aab2c4; padding: 10px 14px; border-radius: 10px; }
QListWidget#nav::item:hover { background: #14181f; color: #eef1f6; }
QListWidget#nav::item:selected { background: #1a1f29; color: #eef1f6; }
QFrame#navline { background: #222835; border: none; }
QPushButton#setOpen {
    color: #c3cad8; background: #14181f; border: 1px solid #222835;
    border-radius: 10px; padding: 6px 14px;
    font-family: "Segoe UI"; font-size: 11px;
}
QPushButton#setOpen:hover { background: #1a1f29; border-color: #2b3342; }
QPushButton#prefsClose {
    background: transparent; border: none; border-radius: 10px;
}
QPushButton#prefsClose:hover { background: #1a1f29; }
QSlider::groove:horizontal {
    height: 4px; background: #1a1f28; border-radius: 2px;
}
QSlider::sub-page:horizontal { background: #3a4354; border-radius: 2px; }
QSlider::handle:horizontal {
    background: #e6e9f0; width: 12px; margin: -5px 0; border-radius: 6px;
}
QSlider::handle:horizontal:hover { background: #ffffff; }
QSlider::handle:horizontal:pressed { background: #c3cad8; }
QPushButton#setOpen:focus, QComboBox:focus { border-color: #6f7789; }
QCheckBox {
    color: #c3cad8; font-family: "Segoe UI"; font-size: 12px; spacing: 8px;
}
QCheckBox::indicator {
    width: 16px; height: 16px; border: 1px solid #2b3342;
    border-radius: 5px; background: #14181f;
}
QCheckBox::indicator:checked { background: #000000; border-color: #6f7789; }
QComboBox {
    color: #e6e9f0; background: #14181f; border: 1px solid #222835;
    border-radius: 10px; padding: 5px 10px;
    font-family: "Segoe UI"; font-size: 12px;
}
QComboBox:hover { border-color: #2b3342; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView {
    background: #14181f; color: #e6e9f0; border: 1px solid #222835;
    selection-background-color: #1a1f29; outline: none;
}
QMessageBox { background: #0e1117; }
QMessageBox QLabel { color: #e6e9f0; font-family: "Segoe UI"; font-size: 12px; }
QMessageBox QPushButton {
    color: #c3cad8; background: #14181f; border: 1px solid #222835;
    border-radius: 9px; padding: 6px 14px; min-width: 60px;
    font-family: "Segoe UI"; font-size: 12px;
}
QMessageBox QPushButton:hover { background: #1a1f29; border-color: #2b3342; }
QPushButton#del {
    background: transparent; border: 1px solid transparent;
    border-radius: 10px; padding: 0;
}
QPushButton#del:hover { background: #1c1216; border-color: #35202a; }
QScrollArea { border: none; background: transparent; }
QWidget#qt_scrollarea_viewport { background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }
QWidget#clipHost { background: transparent; }
QWidget#shotRow, QWidget#bufferRow, QWidget#recordRow {
    background: transparent;
    border: none;
}
QWidget#shotWash {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(255, 216, 140, 0.11),
        stop:0.55 rgba(255, 206, 112, 0.060),
        stop:1 rgba(255, 232, 176, 0.090));
    border: 1px solid rgba(255, 220, 150, 0.20);
    border-radius: 16px;
}
QWidget#bufferWash {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(200, 148, 255, 0.179),
        stop:0.55 rgba(172, 112, 255, 0.101),
        stop:1 rgba(224, 180, 255, 0.146));
    border: 1px solid rgba(206, 158, 255, 0.32);
    border-radius: 16px;
}
QWidget#recordWash {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(255, 64, 64, 0.179),
        stop:0.55 rgba(232, 32, 32, 0.101),
        stop:1 rgba(255, 112, 112, 0.146));
    border: 1px solid rgba(255, 84, 84, 0.32);
    border-radius: 16px;
}
QLabel#shotBadge {
    background: rgba(255, 214, 140, 0.13);
    border: 1px solid rgba(255, 214, 140, 0.22);
    border-radius: 6px;
}
QLabel#bufferBadge {
    background: rgba(200, 148, 255, 0.179);
    border: 1px solid rgba(200, 148, 255, 0.30);
    border-radius: 6px;
}
QLabel#recordBadge {
    background: rgba(255, 64, 64, 0.179);
    border: 1px solid rgba(255, 64, 64, 0.30);
    border-radius: 6px;
}
QLabel#shotTag, QLabel#bufferTag, QLabel#recordTag {
    font-family: "Segoe UI"; font-size: 11px; font-weight: 600;
    padding: 0 9px; border-radius: 6px;
}
QLabel#shotTag {
    color: #ffd88c; background: rgba(255, 214, 140, 0.13);
    border: 1px solid rgba(255, 214, 140, 0.22);
}
QLabel#bufferTag {
    color: #d2a4ff; background: rgba(200, 148, 255, 0.179);
    border: 1px solid rgba(200, 148, 255, 0.30);
}
QLabel#recordTag {
    color: #ff6b6b; background: rgba(255, 64, 64, 0.179);
    border: 1px solid rgba(255, 64, 64, 0.30);
}
QLabel#clipName { color: #e6e9f0; font-family: "Segoe UI"; font-size: 13px; font-weight: 600; }
QLabel#clipMeta { color: #79829a; font-family: "Segoe UI"; font-size: 11px; }
QLabel#emptyTitle { color: #4f586b; font-family: "Segoe UI"; font-size: 15px; font-weight: 600; }
QLabel#version { color: #6f7789; font-family: "Segoe UI"; font-size: 11px; }
QScrollBar:vertical { background: transparent; width: 8px; }
QScrollBar::handle:vertical { background: #262d39; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QMenu {
    background: #14181f; color: #e6e9f0; border: 1px solid #222835;
    border-radius: 8px; padding: 4px;
    font-family: "Segoe UI"; font-size: 12px;
}
QMenu::item { padding: 6px 18px 6px 12px; border-radius: 6px; }
QMenu::item:selected { background: #1a1f29; color: #ffffff; }
QDialog#trimDialog { background: #0b0d11; }
QLabel#trimClock {
    color: #e6e9f0; font-family: "Consolas"; font-size: 12px;
    font-weight: 600;
}
QPushButton#playBtn {
    color: #0b0d11; background: #e6e9f0; border: none;
    border-radius: 17px; font-size: 13px; padding-bottom: 2px;
}
QPushButton#playBtn:hover { background: #ffffff; }
QPushButton#trimGo {
    color: #ffffff; background: #7c3aed; border: none;
    border-radius: 10px; padding: 6px 18px;
    font-family: "Segoe UI"; font-size: 12px;
}
QPushButton#trimGo:hover { background: #8b5cf6; }
QPushButton#trimMark {
    color: #d8c7ff; background: #191231; border: 1px solid #4c2f8f;
    border-radius: 10px; padding: 6px 14px;
    font-family: "Segoe UI"; font-size: 11px; font-weight: 600;
}
QPushButton#trimMark:hover { background: #241842; border-color: #6d43c4; }
QLabel#trimIn, QLabel#trimOut, QLabel#trimDur {
    border-radius: 8px; padding: 4px 10px;
    font-family: "Consolas"; font-size: 11px; font-weight: 600;
}
QLabel#trimIn {
    color: #7ef0b0; background: rgba(52, 211, 153, 0.08);
    border: 1px solid rgba(52, 211, 153, 0.25);
}
QLabel#trimOut {
    color: #ffd166; background: rgba(255, 209, 102, 0.07);
    border: 1px solid rgba(255, 209, 102, 0.22);
}
QLabel#trimDur {
    color: #c3cad8; background: #14181f; border: 1px solid #222835;
}
"""


def _run(args):
    return subprocess.run(args, capture_output=True, text=True,
                          creationflags=subprocess.CREATE_NO_WINDOW,
                          timeout=PROBE_TIMEOUT)


_durations = {}


def duration(path):
    """Probe once per file version; a refresh rebuilds every row."""
    if path.suffix.lower() == ".png":
        return 0.0
    try:
        st = path.stat()
        key = (str(path), st.st_mtime, st.st_size)
        if key in _durations:
            return _durations[key]
    except OSError:
        return 0.0
    try:
        out = _run([str(FFPROBE), "-v", "error", "-show_entries",
                    "format=duration", "-of", "csv=p=0", str(path)]).stdout
        value = float(out.strip())
    except Exception:
        value = 0.0
    _durations[key] = value
    return value


def video_size(path):
    """Width and height of the first video stream; (0, 0) on failure."""
    try:
        out = _run([str(FFPROBE), "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "stream=width,height", "-of", "csv=p=0",
                    str(path)]).stdout.strip()
        width, height = (int(part) for part in out.split(",")[:2])
        return (width, height) if width > 0 and height > 0 else (0, 0)
    except Exception:
        return (0, 0)


def format_time(seconds, precise=True):
    """`m:ss.mmm` for the in/out pills, `m:ss` for the ruler and clock."""
    ms = int(round(max(0.0, float(seconds)) * 1000))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    head = f"{hours}:{minutes:02d}" if hours else f"{minutes}"
    if precise:
        return f"{head}:{secs:02d}.{millis:03d}"
    return f"{head}:{secs:02d}"


def trim_path(path):
    """A free `_trim.mp4` name beside the source; a part file also counts."""
    out = path.with_name(path.stem + "_trim.mp4")
    n = 2
    while out.exists() or out.with_name(out.stem + ".part.mp4").exists():
        out = path.with_name(f"{path.stem}_trim_{n}.mp4")
        n += 1
    return out


def trim_args(src, start, end, out, codec="hevc"):
    """Stream-copy `src[start:end]`; copying keeps the original quality."""
    args = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{start:.3f}", "-i", str(src)]
    if end is not None:
        args += ["-t", f"{end - start:.3f}"]
    args += ["-map", "0:v:0", "-map", "0:a?", "-c", "copy"]
    if codec == "hevc":
        args += ["-tag:v", "hvc1"]  # the tag QuickTime needs
    args += ["-fps_mode", "passthrough", str(out)]
    return args


def trim_clip(src, start, end, out):
    """Save the range as `out` without re-encoding; None when it failed."""
    part = out.with_name(out.stem + ".part.mp4")
    try:
        codec = _run([str(FFPROBE), "-v", "error", "-select_streams", "v:0",
                      "-show_entries", "stream=codec_name", "-of", "csv=p=0",
                      str(src)]).stdout.strip()
    except Exception:
        codec = ""
    try:
        r = subprocess.run(trim_args(src, start, end, part, codec),
                           creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError:
        return None
    if r.returncode == 0 and part.exists() and part.stat().st_size > 0:
        try:
            os.replace(part, out)
            return out
        except OSError:
            pass
    try:
        part.unlink(missing_ok=True)
    except OSError:
        pass
    return None


def extract_frame(path, seconds, width):
    """One accurate frame at `seconds`, scaled to `width`; None on failure."""
    try:
        r = subprocess.run(
            [str(FFMPEG), "-hide_banner", "-loglevel", "error",
             "-ss", f"{max(0.0, float(seconds)):.3f}", "-i", str(path),
             "-frames:v", "1", "-an", "-sn",
             "-vf", f"scale={int(width)}:-2,format=rgb24",
             "-f", "image2pipe", "-vcodec", "png", "-"],
            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0 or not r.stdout:
        return None
    image = QImage.fromData(r.stdout)
    return None if image.isNull() else image


def extract_frames(path, times, width):
    """Extract frames in parallel; daemon threads keep quit instant."""
    results = [None] * len(times)
    lock = threading.Lock()
    pending = iter(range(len(times)))

    def work():
        while True:
            with lock:
                try:
                    index = next(pending)
                except StopIteration:
                    return
            results[index] = extract_frame(path, times[index], width)

    threads = [threading.Thread(target=work, daemon=True)
               for _ in range(min(4, len(times)))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def strip_cache_path(path):
    """Where the cached filmstrip lives for this file version."""
    try:
        stamp = int(path.stat().st_mtime)
    except OSError:
        return None
    return THUMB_DIR / f"{path.stem}_{stamp}_strip.png"


def load_strip(path):
    """The cached filmstrip frames, or [] when it has not been built yet."""
    dest = strip_cache_path(path)
    if dest is None or not dest.exists():
        return []
    sheet = QImage(str(dest))
    if sheet.isNull():
        return []
    width = sheet.width() // STRIP_FRAMES
    if width <= 0:
        return []
    return [sheet.copy(i * width, 0, width, sheet.height())
            for i in range(STRIP_FRAMES)]


def build_strip(path, duration_fn=None, size_fn=None):
    """Extract the filmstrip once, then reuse it from the cache."""
    dest = strip_cache_path(path)
    if dest is None:
        return None
    if dest.exists():
        return dest
    total = (duration_fn or duration)(path)
    width, height = (size_fn or video_size)(path)
    if total <= 0 or width <= 0 or height <= 0:
        return None
    frame_h = max(2, round(STRIP_WIDTH * height / width))
    frame_h -= frame_h % 2
    times = [total * (i + 0.5) / STRIP_FRAMES for i in range(STRIP_FRAMES)]
    frames = extract_frames(path, times, STRIP_WIDTH)
    if any(image is None for image in frames):
        return None
    sheet = QImage(STRIP_WIDTH * STRIP_FRAMES, frame_h, QImage.Format_RGB32)
    sheet.fill(0)
    p = QPainter(sheet)
    for i, image in enumerate(frames):
        scaled = image.scaled(STRIP_WIDTH, frame_h,
                              Qt.KeepAspectRatioByExpanding,
                              Qt.SmoothTransformation)
        left = (scaled.width() - STRIP_WIDTH) // 2
        top = (scaled.height() - frame_h) // 2
        p.drawImage(QRectF(i * STRIP_WIDTH, 0, STRIP_WIDTH, frame_h),
                    scaled, QRectF(left, top, STRIP_WIDTH, frame_h))
    p.end()
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(".part.png")
    if not sheet.save(str(part), "PNG"):
        part.unlink(missing_ok=True)
        return None
    try:
        os.replace(part, dest)
    except OSError:
        part.unlink(missing_ok=True)
        return None
    return dest


def load_image(path):
    """Read a preview with size caps; a crafted image must not exhaust memory."""
    try:
        if path.stat().st_size > MAX_IMAGE_BYTES:
            return None
    except OSError:
        return None
    reader = QImageReader(str(path))
    size = reader.size()
    if size.isValid() and size.width() * size.height() > MAX_IMAGE_PIXELS:
        return None
    img = reader.read()
    return None if img.isNull() else img


def thumbnail(path):
    """A frame 10% in, cached next to the app data."""
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() == ".png":
        dest = THUMB_DIR / f"{path.stem}_{int(path.stat().st_mtime)}_shot.png"
        if not dest.exists():
            img = load_image(path)
            if img is None:
                return None
            img = img.scaled(THUMB_W * 2, THUMB_H * 2,
                             Qt.KeepAspectRatioByExpanding,
                             Qt.SmoothTransformation)
            if not img.save(str(dest)):
                return None
        return dest if dest.exists() else None
    dest = THUMB_DIR / f"{path.stem}_{int(path.stat().st_mtime)}_v2.png"
    if not dest.exists():
        dur = duration(path)
        ss = max(1.0, dur * 0.1) if dur else 1.0
        try:
            _run([str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
                  "-ss", f"{ss:.2f}", "-i", str(path), "-frames:v", "1",
                  "-vf", f"scale={THUMB_W * 2}:-1", str(dest)])
        except (OSError, subprocess.TimeoutExpired):
            return None
    return dest if dest.exists() else None


def cached_thumbnail(path):
    """The library thumbnail if it is already cached; never runs ffmpeg."""
    try:
        stamp = int(path.stat().st_mtime)
    except OSError:
        return None
    suffix = "_shot.png" if path.suffix.lower() == ".png" else "_v2.png"
    dest = THUMB_DIR / f"{path.stem}_{stamp}{suffix}"
    if not dest.exists():
        return None
    image = QImage(str(dest))
    return None if image.isNull() else image


class ThumbnailLoader(QObject):
    """Build thumbnails off the UI thread; rows show a placeholder."""
    ready = Signal(str, str, float)

    def __init__(self):
        super().__init__()
        self._queue = queue.Queue()
        self._queued = set()
        self._lock = threading.Lock()
        for _ in range(2):
            threading.Thread(target=self._work, daemon=True).start()

    def request(self, path):
        key = str(path)
        with self._lock:
            if key in self._queued:
                return
            self._queued.add(key)
        # Capture the functions now, so a later monkeypatch or reload cannot
        # change how an already queued job runs.
        self._queue.put((path, thumbnail, duration))

    def _work(self):
        while True:
            path, thumb_fn, dur_fn = self._queue.get()
            try:
                png = thumb_fn(path)
                seconds = 0.0 if path.suffix.lower() == ".png" else dur_fn(path)
            except Exception:
                png, seconds = None, 0.0
            with self._lock:
                self._queued.discard(str(path))
            self.ready.emit(str(path), str(png) if png else "", seconds)


_thumbnail_loader = None


def thumbnail_loader():
    global _thumbnail_loader
    if _thumbnail_loader is None:
        _thumbnail_loader = ThumbnailLoader()
    return _thumbnail_loader


class StripCache:
    """Build filmstrips in the background so Trim opens ready."""

    def __init__(self):
        self._queue = queue.Queue()
        self._queued = set()
        self._lock = threading.Lock()
        threading.Thread(target=self._work, daemon=True).start()

    def request(self, path):
        dest = strip_cache_path(path)
        if dest is None or dest.exists():
            return
        key = str(path)
        with self._lock:
            if key in self._queued:
                return
            self._queued.add(key)
        # Capture the probes now, so a later monkeypatch or reload cannot
        # change how an already queued job runs.
        self._queue.put((path, duration, video_size))

    def _work(self):
        while True:
            path, duration_fn, size_fn = self._queue.get()
            try:
                build_strip(path, duration_fn, size_fn)
            except Exception:
                pass
            with self._lock:
                self._queued.discard(str(path))


_strip_cache = None


def strip_cache():
    global _strip_cache
    if _strip_cache is None:
        _strip_cache = StripCache()
    return _strip_cache


def rounded(pixmap, radius=12):
    out = QPixmap(pixmap.size())
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0, 0, pixmap.width(), pixmap.height(), radius, radius)
    p.setClipPath(path)
    p.drawPixmap(0, 0, pixmap)
    p.end()
    return out


def clock(seconds):
    seconds = int(round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def size_text(n):
    if n <= 0:
        return "0 KB"
    if n >= 2**30:
        return f"{n / 2**30:.2f} GB"
    if n >= 2**20:
        return f"{n / 2**20:.0f} MB"
    return f"{max(1, round(n / 2**10))} KB"


def file_mtime(path):
    """The mtime, or 0 when the file vanished between listing and refresh."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def replay_length_text(seconds):
    minutes, sec = divmod(seconds, 60)
    if sec:
        return f"{minutes} min {sec} s"
    return "1 minute" if minutes == 1 else f"{minutes} minutes"


def replay_label(seconds):
    minutes, sec = divmod(seconds, 60)
    return f"{minutes}:{sec:02d}" if sec else f"{minutes} min"


def minute_bytes(mbps):
    """One minute of video plus the AAC track, in bytes."""
    return (mbps + AUDIO_MBPS) * 1_000_000 / 8 * 60


def bitrate_estimate_text(mbps, replay_seconds):
    per_min = minute_bytes(mbps)
    buffer = per_min * replay_seconds / 60
    return (f"Replay buffer: ~{size_text(per_min)} per minute "
            f"({replay_length_text(replay_seconds)} ≈ {size_text(buffer)}).\n"
            f"Manual recording: ~{size_text(per_min)} per minute.\n"
            "Estimates use the target bitrate; simple scenes use less.")


def mic_devices():
    """WASAPI input names for Preferences; empty if the audio stack fails."""
    try:
        import pyaudiowpatch as pyaudio
        pa = pyaudio.PyAudio()
    except Exception:
        return []
    try:
        wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        names = []
        for dev in pa.get_device_info_generator():
            name = dev["name"]
            if (dev["hostApi"] == wasapi["index"]
                    and dev["maxInputChannels"] > 0
                    and not dev.get("isLoopbackDevice")
                    and name not in names):
                names.append(name)
        return names
    except Exception:
        return []
    finally:
        try:
            pa.terminate()
        except Exception:
            pass


def recycle(path):
    """Move to the Recycle Bin (FOF_ALLOWUNDO) so a misclick is undoable."""
    class Op(ctypes.Structure):
        _fields_ = [("hwnd", ctypes.c_void_p),
                    ("wFunc", ctypes.c_uint),
                    ("pFrom", ctypes.c_wchar_p),
                    ("pTo", ctypes.c_wchar_p),
                    ("fFlags", ctypes.c_ushort),
                    ("aborted", ctypes.c_int),
                    ("nameMappings", ctypes.c_void_p),
                    ("progress", ctypes.c_wchar_p)]

    keep = ctypes.create_unicode_buffer(str(path), len(str(path)) + 2)
    op = Op()
    op.wFunc = 3                                    # FO_DELETE
    op.pFrom = ctypes.cast(keep, ctypes.c_wchar_p)  # double-NUL terminated
    op.fFlags = 0x0040 | 0x0010 | 0x0004 | 0x0400   # UNDO|NOCONFIRM|SILENT|NOERRORUI
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0


def logo_pixmap(size=32):
    """The app mark: rounded tile with the red record dot."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    k = size / 64.0
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#151a23"))
    p.drawRoundedRect(2 * k, 2 * k, 60 * k, 60 * k, 14 * k, 14 * k)
    p.setBrush(QColor("#ff4d5e"))
    p.drawEllipse(18 * k, 18 * k, 28 * k, 28 * k)
    p.end()
    return pm


def app_icon():
    icon = QIcon()
    for size in (16, 24, 32, 48, 64):
        icon.addPixmap(logo_pixmap(size))
    return icon


def gear_pixmap(size=18):
    """Eight-tooth gear mark for the settings button."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(size / 2, size / 2)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#aab2c4"))
    for i in range(8):
        p.save()
        p.rotate(i * 45)
        p.drawRoundedRect(QRectF(-size * 0.09, -size * 0.46,
                                 size * 0.18, size * 0.22), 1, 1)
        p.restore()
    p.drawEllipse(QPointF(0, 0), size * 0.30, size * 0.30)
    p.setCompositionMode(QPainter.CompositionMode_Clear)
    p.drawEllipse(QPointF(0, 0), size * 0.13, size * 0.13)
    p.end()
    return pm


def noise_pixmap(size=192):
    """Fine white grain tile, built once and tiled over the panel."""
    rng = random.Random(7)
    data = bytearray()
    for _ in range(size * size):
        data += bytes((255, 255, 255, rng.getrandbits(3)))
    img = QImage(bytes(data), size, size, QImage.Format_ARGB32)
    return QPixmap.fromImage(img.copy())


class Panel(QWidget):
    """Root surface: the translucent stylesheet background plus faint grain."""

    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._grain = None
        self.grain = True

    def set_alpha(self, percent):
        self.setStyleSheet(
            f"QWidget#root {{ background: rgba(11, 13, 17, {percent / 100:.2f});"
            " border: 1px solid rgba(255, 255, 255, 0.07);"
            " border-radius: 18px; }")

    def set_grain(self, on):
        self.grain = on
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.grain:
            return
        if self._grain is None:
            self._grain = noise_pixmap()
        p = QPainter(self)
        path = QPainterPath()
        path.addRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2),
                            17, 17)
        p.setClipPath(path)
        p.drawTiledPixmap(0, 0, self.width(), self.height(), self._grain)
        p.end()


class Header(QWidget):
    """Empty header space drags the frameless window; buttons still click."""

    def __init__(self, window):
        super().__init__()
        self._window = window
        self._grab = None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._grab = event.globalPosition().toPoint() - self._window.pos()

    def mouseMoveEvent(self, event):
        if self._grab is not None and event.buttons() & Qt.LeftButton:
            if not self._window.isMaximized():
                self._window.move(event.globalPosition().toPoint() - self._grab)

    def mouseReleaseEvent(self, event):
        self._grab = None

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            toggle = getattr(self._window, "toggle_max", None)
            if toggle:
                toggle()


class Combo(QComboBox):
    """Dropdown with a chevron; the styled sub-control draws none."""

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor("#8a93a6"), 1.5)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        x = self.width() - 16
        y = self.height() / 2 - 2
        p.drawLine(QPointF(x - 4, y), QPointF(x, y + 4))
        p.drawLine(QPointF(x, y + 4), QPointF(x + 4, y))
        p.end()


class Check(QCheckBox):
    """Checkbox with a drawn tick; the styled indicator is just a square."""

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor("#eef1f6"), 1.8)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        top = (self.height() - 16) / 2
        p.drawLine(QPointF(4, top + 7), QPointF(6.5, top + 10))
        p.drawLine(QPointF(6.5, top + 10), QPointF(11.5, top + 4))
        p.end()


class CloseDot(QPushButton):
    """Close control drawn as a record dot, like the app mark."""

    def __init__(self, parent=None, color="#ff4d5e", hover="#ff8a95"):
        super().__init__(parent)
        self._color = QColor(color)
        self._hover = QColor(hover)
        self.setObjectName("winbtnClose")
        self.setFixedSize(36, 32)
        self.setToolTip("Close")
        self.setAccessibleName("Close")
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(self._hover if self.underMouse() else self._color)
        d = 12
        p.drawEllipse(QRectF((self.width() - d) / 2,
                             (self.height() - d) / 2, d, d))
        p.end()


class Settings(QDialog):
    """Preferences: a section rail on the left, settings on the right."""

    def __init__(self, studio):
        super().__init__(studio)
        self.studio = studio
        self.setWindowTitle("Fragloop Preferences")
        self.setWindowIcon(app_icon())
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowModality(Qt.NonModal)
        self.setFixedSize(760, 600)
        escape = QShortcut(QKeySequence("Escape"), self)
        escape.activated.connect(self.close)

        panel = QWidget()
        panel.setObjectName("prefs")
        panel.setAttribute(Qt.WA_StyledBackground, True)
        shell = QVBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.addWidget(panel)

        outer = QVBoxLayout(panel)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = Header(self)
        header.setFixedHeight(52)
        head = QHBoxLayout(header)
        head.setContentsMargins(22, 0, 14, 0)
        head.setSpacing(9)
        head.addWidget(Logo(20))
        title = QLabel("Preferences")
        title.setObjectName("prefsTitle")
        head.addWidget(title)
        head.addStretch(1)
        close = CloseDot(self, "#6f7789", "#c3cad8")
        close.setObjectName("prefsClose")
        close.clicked.connect(self.close)
        head.addWidget(close)
        outer.addWidget(header)

        line = QFrame()
        line.setObjectName("divider")
        line.setFixedHeight(1)
        outer.addWidget(line)

        body = QHBoxLayout()
        body.setContentsMargins(16, 14, 20, 0)
        body.setSpacing(0)

        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFixedWidth(168)
        self.nav.setFocusPolicy(Qt.NoFocus)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for name in ("General", "Appearance", "Clips", "Storage", "About"):
            item = QListWidgetItem(name)
            item.setSizeHint(QSize(0, 38))
            self.nav.addItem(item)
        body.addWidget(self.nav)

        navline = QFrame()
        navline.setObjectName("navline")
        navline.setFixedWidth(1)
        body.addWidget(navline)

        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)
        outer.addLayout(body, 1)

        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 22, 12)
        foot.addStretch(1)
        hint = QLabel("Changes save automatically")
        hint.setObjectName("rowValue")
        foot.addWidget(hint)
        outer.addLayout(foot)

        for page in (self.general_page(), self.appearance_page(),
                     self.clips_page(), self.storage_page(),
                     self.about_page()):
            # Pages can outgrow the fixed window (the General page already
            # does at 100% scaling), so let each one scroll instead of
            # clipping its last rows.
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setWidget(page)
            self.stack.addWidget(scroll)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)

    def page(self, title):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 8, 18, 8)
        lay.setSpacing(14)
        head = QLabel(title)
        head.setObjectName("pageTitle")
        lay.addWidget(head)
        return page, lay

    @staticmethod
    def section(lay, text):
        label = QLabel(text)
        label.setObjectName("section")
        lay.addWidget(label)

    def check(self, lay, text, key, default, on_change=None):
        box = Check(text)
        box.setChecked(self.studio.settings.value(key, default, bool))

        def changed(on):
            self.studio.settings.setValue(key, on)
            if on_change:
                on_change(on)

        box.toggled.connect(changed)
        lay.addWidget(box)
        return box

    @staticmethod
    def info(lay, text, value, keycap=False):
        row = QHBoxLayout()
        label = QLabel(text)
        label.setObjectName("rowLabel")
        row.addWidget(label)
        row.addStretch(1)
        val = QLabel(value)
        val.setObjectName("keycap" if keycap else "rowValue")
        row.addWidget(val)
        lay.addLayout(row)

    def general_page(self):
        page, lay = self.page("General")
        self.section(lay, "Window")
        self.check(lay, "Remember window size and position",
                   "remember_geometry", True)
        self.check(lay, "Keep Fragloop above other windows",
                   "always_on_top", False, self.studio.set_always_on_top)

        self.section(lay, "Recording")
        self.info(lay, "Save replay", "Alt + P", True)
        self.info(lay, "Take screenshot", "Alt + F", True)
        self.info(lay, "Start or stop recording", "Alt + G", True)

        row = QHBoxLayout()
        label = QLabel("Replay buffer")
        label.setObjectName("rowLabel")
        row.addWidget(label)
        row.addStretch(1)
        self.replay_value = QLabel()
        self.replay_value.setObjectName("rowValue")
        row.addWidget(self.replay_value)
        lay.addLayout(row)

        self.replay = QSlider(Qt.Horizontal)
        self.replay.setRange(60, 900)
        self.replay.setSingleStep(1)
        self.replay.setPageStep(30)
        self.replay.setAccessibleName("Replay buffer length")
        value = self.studio.replay_seconds
        self.replay.setValue(value)
        self.replay_value.setText(replay_label(value))
        self.replay.valueChanged.connect(self.on_replay_seconds)
        lay.addWidget(self.replay)

        ends = QHBoxLayout()
        low = QLabel("1 min")
        low.setObjectName("rowValue")
        high = QLabel("15 min")
        high.setObjectName("rowValue")
        ends.addWidget(low)
        ends.addStretch(1)
        ends.addWidget(high)
        lay.addLayout(ends)

        self.replay_hint = QLabel()
        self.replay_hint.setObjectName("rowValue")
        self.replay_hint.setWordWrap(True)
        self.replay_hint.setText(self.replay_text(value))
        lay.addWidget(self.replay_hint)

        self.section(lay, "Video")
        row = QHBoxLayout()
        label = QLabel("Bitrate")
        label.setObjectName("rowLabel")
        row.addWidget(label)
        row.addStretch(1)
        self.bitrate_value = QLabel()
        self.bitrate_value.setObjectName("rowValue")
        row.addWidget(self.bitrate_value)
        lay.addLayout(row)

        self.bitrate = QSlider(Qt.Horizontal)
        self.bitrate.setRange(BITRATE_MIN, BITRATE_MAX)
        self.bitrate.setSingleStep(5)
        self.bitrate.setPageStep(10)
        self.bitrate.setAccessibleName("Video bitrate")
        try:
            value = int(self.studio.settings.value("video_bitrate", 80))
        except (TypeError, ValueError):
            value = 80
        value = min(BITRATE_MAX, max(BITRATE_MIN, value))
        self.bitrate.setValue(value)
        self.bitrate_value.setText(f"{value} Mbps")
        self.bitrate_timer = QTimer(self)
        self.bitrate_timer.setSingleShot(True)
        self.bitrate_timer.setInterval(350)
        self.bitrate_timer.timeout.connect(self.save_bitrate)
        self.bitrate.valueChanged.connect(self.on_bitrate)
        self.bitrate.sliderReleased.connect(self.save_bitrate)
        lay.addWidget(self.bitrate)

        ends = QHBoxLayout()
        low = QLabel(f"{BITRATE_MIN} Mbps")
        low.setObjectName("rowValue")
        high = QLabel(f"{BITRATE_MAX} Mbps")
        high.setObjectName("rowValue")
        ends.addWidget(low)
        ends.addStretch(1)
        ends.addWidget(high)
        lay.addLayout(ends)

        self.bitrate_hint = QLabel(bitrate_estimate_text(
            value, self.studio.replay_seconds))
        self.bitrate_hint.setObjectName("rowValue")
        self.bitrate_hint.setWordWrap(True)
        lay.addWidget(self.bitrate_hint)

        self.section(lay, "Microphone")
        row = QHBoxLayout()
        label = QLabel("Input")
        label.setObjectName("rowLabel")
        row.addWidget(label)
        row.addStretch(1)
        self.mic = Combo()
        self.mic.setAccessibleName("Microphone input")
        self.mic.setMaximumWidth(320)
        self.mic.currentIndexChanged.connect(self.on_mic)
        row.addWidget(self.mic)
        lay.addLayout(row)
        self.mic_hint = QLabel("Mixed into replay saves and recordings. "
                               "System audio is always captured.")
        self.mic_hint.setObjectName("rowValue")
        self.mic_hint.setWordWrap(True)
        lay.addWidget(self.mic_hint)
        self.refresh_mic()
        lay.addStretch(1)
        return page

    def refresh_mic(self):
        """Re-read the engine's mic toggle and rebuild the device list."""
        settings = self.studio.settings
        settings.sync()
        device = str(settings.value("mic_device", "") or "")
        on = settings.value("mic_enabled", False, bool)
        devices = mic_devices()
        if device and device not in devices:
            devices.append(device)  # unplugged, but still the saved choice
        self.mic.blockSignals(True)
        self.mic.clear()
        self.mic.addItems(["Off", "System default", *devices])
        if not on:
            self.mic.setCurrentIndex(0)
        elif device:
            index = self.mic.findText(device)
            self.mic.setCurrentIndex(index if index >= 0 else 1)
        else:
            self.mic.setCurrentIndex(1)
        self.mic.blockSignals(False)

    def on_mic(self, index):
        settings = self.studio.settings
        settings.setValue("mic_enabled", index != 0)
        if index == 1:
            settings.setValue("mic_device", "")
        elif index > 1:
            settings.setValue("mic_device", self.mic.currentText())
        settings.sync()

    @staticmethod
    def replay_text(seconds):
        return (f"Alt+P saves the last {replay_length_text(seconds)}. "
                "Longer buffers use more disk.")

    def appearance_page(self):
        page, lay = self.page("Appearance")
        self.section(lay, "Glass")
        row = QHBoxLayout()
        label = QLabel("Panel opacity")
        label.setObjectName("rowLabel")
        row.addWidget(label)
        row.addStretch(1)
        self.opacity_value = QLabel()
        self.opacity_value.setObjectName("rowValue")
        row.addWidget(self.opacity_value)
        lay.addLayout(row)

        self.opacity = QSlider(Qt.Horizontal)
        self.opacity.setRange(75, 100)
        value = int(self.studio.settings.value("opacity", 95))
        self.opacity.setValue(value)
        self.opacity_value.setText(f"{value}%")
        self.opacity.valueChanged.connect(self.on_opacity)
        lay.addWidget(self.opacity)

        self.check(lay, "Grain texture", "grain", True,
                   self.studio.root.set_grain)
        hint = QLabel("Lower opacity lets more of the desktop show through.")
        hint.setObjectName("rowValue")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addStretch(1)
        return page

    def clips_page(self):
        page, lay = self.page("Clips")
        self.section(lay, "Library")
        row = QHBoxLayout()
        label = QLabel("Sort by")
        label.setObjectName("rowLabel")
        row.addWidget(label)
        row.addStretch(1)
        self.sort = Combo()
        self.sort.addItems(["Newest first", "Oldest first"])
        self.sort.setCurrentIndex(
            0 if self.studio.settings.value("sort_newest", True, bool) else 1)
        self.sort.currentIndexChanged.connect(self.on_sort)
        row.addWidget(self.sort)
        lay.addLayout(row)

        self.check(lay, "Ask before deleting a clip", "confirm_delete", True)
        hint = QLabel("Deleted clips go to the Recycle Bin, so a misclick "
                      "can be undone.")
        hint.setObjectName("rowValue")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addStretch(1)
        return page

    def storage_page(self):
        page, lay = self.page("Storage")
        self.section(lay, "Folders")
        self.folder_row(lay, "Screenshots", SHOT_DIR)
        self.folder_row(lay, "Replay buffer", REPLAY_DIR)
        self.folder_row(lay, "Recordings", RECORD_DIR)
        self.folder_row(lay, "Buffer cache", BUFFER_DIR)
        self.storage_hint = QLabel(
            f"The recorder keeps the last "
            f"{replay_length_text(self.studio.replay_seconds)} in the buffer. "
            "Saved clips stay in Videos\\Fragloop until you delete them.")
        self.storage_hint.setObjectName("rowValue")
        self.storage_hint.setWordWrap(True)
        lay.addWidget(self.storage_hint)

        self.section(lay, "Space")
        try:
            probe = OUT_DIR if OUT_DIR.exists() else OUT_DIR.parent
            free = shutil.disk_usage(probe).free
        except OSError:
            free = 0
        self.info(lay, "Free on this drive",
                  f"{size_text(free)} available" if free else "Unavailable")
        lay.addStretch(1)
        return page

    def folder_row(self, lay, title, path):
        row = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(2)
        label = QLabel(title)
        label.setObjectName("rowLabel")
        where = QLabel(str(path))
        where.setObjectName("path")
        where.setTextFormat(Qt.PlainText)
        where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        col.addWidget(label)
        col.addWidget(where)
        row.addLayout(col, 1)
        btn = QPushButton("Open")
        btn.setObjectName("setOpen")
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(lambda: self.open_folder(path))
        row.addWidget(btn)
        lay.addLayout(row)

    @staticmethod
    def open_folder(path):
        try:
            path.mkdir(parents=True, exist_ok=True)
            os.startfile(path)
        except OSError as e:
            box = QMessageBox(QMessageBox.Warning, "Could not open folder",
                              f"{path}\n\n{e}", QMessageBox.Ok)
            box.setTextFormat(Qt.PlainText)
            box.exec()

    def about_page(self):
        page, lay = self.page("About")
        row = QHBoxLayout()
        row.setSpacing(14)
        row.addWidget(Logo(54))
        col = QVBoxLayout()
        col.setSpacing(2)
        name = QLabel("Fragloop")
        name.setObjectName("aboutName")
        ver = QLabel(f"Version {APP_VERSION}")
        ver.setObjectName("rowValue")
        col.addWidget(name)
        col.addWidget(ver)
        col.addStretch(1)
        row.addLayout(col)
        row.addStretch(1)
        lay.addLayout(row)

        text = QLabel("A local replay buffer and clip library for Windows. "
                      "Clips stay on this PC.")
        text.setObjectName("aboutText")
        text.setWordWrap(True)
        lay.addWidget(text)
        link = QLabel('<a href="https://github.com/shaankatoch304/Fragloop" '
                      'style="color:#aab2c4; text-decoration:none;">'
                      'GitHub repository</a>')
        link.setOpenExternalLinks(True)
        lay.addWidget(link)
        note = QLabel("Bundled FFmpeg is licensed under GPLv3.")
        note.setObjectName("rowValue")
        lay.addWidget(note)
        lay.addStretch(1)
        return page

    def on_opacity(self, value):
        self.opacity_value.setText(f"{value}%")
        self.studio.root.set_alpha(value)
        self.studio.settings.setValue("opacity", value)

    def on_bitrate(self, value):
        self.bitrate_value.setText(f"{value} Mbps")
        self.bitrate_hint.setText(bitrate_estimate_text(
            value, self.studio.replay_seconds))
        # A drag writes once on release; keyboard and wheel changes settle.
        if not self.bitrate.isSliderDown():
            self.bitrate_timer.start()

    def save_bitrate(self):
        self.bitrate_timer.stop()
        self.studio.settings.setValue("video_bitrate", self.bitrate.value())
        self.studio.settings.sync()      # the engine reads this live

    def on_replay_seconds(self, value):
        self.replay_value.setText(replay_label(value))
        self.replay_hint.setText(self.replay_text(value))
        self.bitrate_hint.setText(bitrate_estimate_text(
            self.bitrate.value(), value))
        self.studio.settings.setValue("replay_seconds", value)
        self.studio.settings.sync()      # the engine reads this live
        self.studio.set_replay_seconds(value)
        self.storage_hint.setText(
            f"The recorder keeps the last {replay_length_text(value)} "
            "in the buffer. Saved clips stay in Videos\\Fragloop until you "
            "delete them.")

    def on_sort(self, index):
        self.studio.settings.setValue("sort_newest", index == 0)
        self.studio.refresh()


def trash_icon(color="#aeb8ca"):
    """Bin glyph at 2x, so it stays sharp on scaled displays."""
    icon = QIcon()
    for size in (16, 20, 24, 32):
        pm = QPixmap(size * 2, size * 2)
        pm.setDevicePixelRatio(2.0)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        k = size / 32.0
        pen = QPen(QColor(color), max(1.5, 2.6 * k))
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)

        p.drawLine(QPointF(5 * k, 9 * k), QPointF(27 * k, 9 * k))   # lid
        handle = QPainterPath()                                     # handle
        handle.moveTo(12 * k, 9 * k)
        handle.lineTo(12.5 * k, 5.5 * k)
        handle.lineTo(19.5 * k, 5.5 * k)
        handle.lineTo(20 * k, 9 * k)
        p.drawPath(handle)
        body = QPainterPath()                                       # body
        body.moveTo(8 * k, 10 * k)
        body.lineTo(9.2 * k, 26 * k)
        body.quadTo(9.4 * k, 27 * k, 10.6 * k, 27 * k)
        body.lineTo(21.4 * k, 27 * k)
        body.quadTo(22.6 * k, 27 * k, 22.8 * k, 26 * k)
        body.lineTo(24 * k, 10 * k)
        p.drawPath(body)
        for x1, x2 in ((13, 13.6), (16, 16), (19, 18.4)):           # ribs
            p.drawLine(QPointF(x1 * k, 13 * k), QPointF(x2 * k, 23 * k))
        p.end()
        icon.addPixmap(pm)
    return icon


def camera_pixmap(size=18, color="#f0cd8b"):
    """Clean camera outline at 2x, so it stays sharp on scaled displays."""
    dpr = 2.0
    pm = QPixmap(round(size * dpr), round(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    k = size / 24.0
    pen = QPen(QColor(color), max(1.2, 1.6 * k))
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(3.2 * k, 8 * k, 17.6 * k, 10.8 * k), 2.8 * k, 2.8 * k)
    p.drawLine(QPointF(9 * k, 8 * k), QPointF(10 * k, 5.2 * k))
    p.drawLine(QPointF(10 * k, 5.2 * k), QPointF(14 * k, 5.2 * k))
    p.drawLine(QPointF(14 * k, 5.2 * k), QPointF(15 * k, 8 * k))
    p.drawEllipse(QPointF(12 * k, 13.3 * k), 3 * k, 3 * k)
    p.end()
    return pm


def replay_pixmap(size=18, color="#d0a2ff"):
    """Counter-clockwise replay arrow at 2x, matching the camera badge."""
    dpr = 2.0
    pm = QPixmap(round(size * dpr), round(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    k = size / 24.0
    pen = QPen(QColor(color), max(1.2, 1.6 * k))
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(5 * k, 5 * k, 14 * k, 14 * k), 100 * 16, 330 * 16)
    angle = math.radians(70)
    end = QPointF(12 * k + 7 * k * math.cos(angle),
                  12 * k - 7 * k * math.sin(angle))
    tangent = QPointF(-math.sin(angle), -math.cos(angle))
    normal = QPointF(-tangent.y(), tangent.x())
    head = QPainterPath()
    head.moveTo(end + tangent * (4.2 * k))
    head.lineTo(end + normal * (2.7 * k))
    head.lineTo(end - normal * (2.7 * k))
    head.closeSubpath()
    p.setBrush(QColor(color))
    p.drawPath(head)
    p.end()
    return pm


def record_pixmap(size=18, color="#ff5c5c"):
    """Filled record dot at 2x, matching the other badges."""
    dpr = 2.0
    pm = QPixmap(round(size * dpr), round(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    k = size / 24.0
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(QPointF(12 * k, 12 * k), 5 * k, 5 * k)
    p.end()
    return pm


class Logo(QWidget):
    """Painted at the widget's real pixel size so it never clips or blurs."""

    def __init__(self, size=30):
        super().__init__()
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        scale = self.devicePixelRatioF()
        p.drawPixmap(self.rect(),
                     logo_pixmap(round(self.width() * scale)))


def explorer_select_command(path):
    """Explorer command that opens the folder with the file selected."""
    return f'explorer /select,"{path}"'


class _StripLoader(QObject):
    """Extract a few evenly spaced frames for the timeline, off the UI thread."""

    ready = Signal(list)

    def __init__(self, path, total, count, parent=None):
        super().__init__(parent)
        self.path = path
        self.total = total
        self.count = count

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        times = [self.total * (i + 0.5) / self.count
                 for i in range(self.count)]
        images = extract_frames(self.path, times, STRIP_WIDTH)
        frames = [image for image in images if image is not None]
        try:
            self.ready.emit(frames)
        except RuntimeError:
            pass  # the dialog closed


class _PreviewLoader(QObject):
    """One worker; a new request replaces a pending one instead of queueing."""

    frame_ready = Signal(float, QImage)

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.path = path
        self._wake = threading.Condition()
        self._seconds = None
        self._stop = False
        threading.Thread(target=self._run, daemon=True).start()

    def request(self, seconds):
        with self._wake:
            self._seconds = seconds
            self._wake.notify()

    def stop(self):
        with self._wake:
            self._stop = True
            self._wake.notify()

    def _run(self):
        while True:
            with self._wake:
                while self._seconds is None and not self._stop:
                    self._wake.wait()
                if self._stop:
                    return
                seconds, self._seconds = self._seconds, None
            image = extract_frame(self.path, seconds, 760)
            if image is None:
                continue
            try:
                self.frame_ready.emit(seconds, image)
            except RuntimeError:
                return  # the dialog closed


class PreviewCanvas(QWidget):
    """The frame with the purple selection frame used by the editor."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = None
        self.setMinimumHeight(180)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_image(self, image):
        self.image = image
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#000000"))
        if self.image is None or self.image.isNull():
            return
        scaled = self.image.scaled(self.size(), Qt.KeepAspectRatio,
                                   Qt.SmoothTransformation)
        target = QRectF((self.width() - scaled.width()) / 2,
                        (self.height() - scaled.height()) / 2,
                        scaled.width(), scaled.height())
        p.drawImage(target, scaled)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#a06cff"), 1))
        p.drawRect(target.adjusted(0.5, 0.5, -0.5, -0.5))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#ffffff"))
        for x, y in ((target.left(), target.top()),
                     (target.right(), target.top()),
                     (target.left(), target.bottom()),
                     (target.right(), target.bottom())):
            p.drawRect(QRectF(x - 3, y - 3, 6, 6))


class _Player(QObject):
    """One ffmpeg pipe for smooth preview playback; no per-frame seeks."""

    frame_ready = Signal(float, QImage)
    finished = Signal()
    FPS = 20
    WIDTH = 640

    def __init__(self, path, size, parent=None):
        super().__init__(parent)
        self.path = path
        self.source_width, self.source_height = size
        self._proc = None
        self._gen = 0
        self._lock = threading.Lock()
        self._out_size = (self.WIDTH, 360)

    def start(self, seconds):
        self.stop()
        if self.source_width <= 0 or self.source_height <= 0:
            return
        height = max(2, round(self.WIDTH * self.source_height
                              / self.source_width))
        height -= height % 2
        self._out_size = (self.WIDTH, height)
        with self._lock:
            self._gen += 1
            gen = self._gen
        threading.Thread(target=self._run, args=(seconds, gen),
                         daemon=True).start()

    def stop(self):
        with self._lock:
            self._gen += 1
            proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass

    def _run(self, seconds, gen):
        width, height = self._out_size
        frame_bytes = width * height * 3
        try:
            proc = subprocess.Popen(
                [str(FFMPEG), "-hide_banner", "-loglevel", "error",
                 "-ss", f"{max(0.0, seconds):.3f}", "-i", str(self.path),
                 "-an", "-sn",
                 "-vf", f"fps={self.FPS},scale={width}:{height},format=rgb24",
                 "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError:
            self._finished(gen)
            return
        with self._lock:
            if gen != self._gen:
                proc.kill()
                return
            self._proc = proc
        index = 0
        started = None
        try:
            while True:
                data = proc.stdout.read(frame_bytes)
                if not data or len(data) < frame_bytes:
                    break
                with self._lock:
                    if gen != self._gen:
                        return
                image = QImage(data, width, height, width * 3,
                               QImage.Format_RGB888).copy()
                try:
                    self.frame_ready.emit(seconds + index / self.FPS, image)
                except RuntimeError:
                    return  # the dialog closed
                index += 1
                if started is None:
                    started = time.monotonic()
                delay = started + index / self.FPS - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
        finally:
            try:
                proc.kill()
            except OSError:
                pass
            self._finished(gen)

    def _finished(self, gen):
        with self._lock:
            if gen != self._gen:
                return
        try:
            self.finished.emit()
        except RuntimeError:
            pass


class TrimTimeline(QWidget):
    """Filmstrip with draggable in/out handles and a scrubbable playhead."""

    changed = Signal(float, float)
    seeked = Signal(float)
    RULER_TOP = 28
    RULER_H = 22
    STRIP_TOP = 60

    def __init__(self, total, parent=None):
        super().__init__(parent)
        self.total = max(float(total), 0.0)
        self.start = 0.0
        self.end = self.total
        self.playhead = 0.0
        self.frames = []
        self._drag = None
        self._hover = None
        self._grab = 0.0
        self.split_at = None
        self.split_base = None
        self.keep_side = None
        self.setMinimumHeight(152)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Drag the purple handles to set the trim; click to "
                        "scrub; press I / O to mark the playhead")

    def set_frames(self, frames):
        self.frames = list(frames)
        self.update()

    def set_range(self, start, end):
        if self.total <= 0:
            return
        self.drop_split()
        self.start = max(0.0, min(float(start), self.total))
        self.end = max(self.start, min(float(end), self.total))
        self.update()

    def drop_split(self):
        self.split_at = None
        self.split_base = None
        self.keep_side = None
        self.update()

    def set_split(self, seconds):
        """Split the selection at `seconds`; the right part is kept."""
        if self.total <= 0 or not (self.start + 0.05 < seconds < self.end - 0.05):
            return False
        self.split_base = (self.start, self.end)
        self.split_at = float(seconds)
        self.keep_side = "right"
        self.start = self.split_at
        self.end = self.split_base[1]
        self.playhead = self.split_at
        self.changed.emit(self.start, self.end)
        self.seeked.emit(self.playhead)
        self.update()
        return True

    def keep(self, side):
        """Keep the left or right half of a split selection."""
        if self.split_at is None or self.split_base is None:
            return
        self.keep_side = "left" if side == "left" else "right"
        if self.keep_side == "left":
            self.start, self.end = self.split_base[0], self.split_at
        else:
            self.start, self.end = self.split_at, self.split_base[1]
        self.playhead = self.start
        self.changed.emit(self.start, self.end)
        self.seeked.emit(self.playhead)
        self.update()

    def clear_split(self):
        """Restore the range that was split."""
        if self.split_at is None:
            return
        if self.split_base is not None:
            self.start, self.end = self.split_base
        self.drop_split()
        self.changed.emit(self.start, self.end)
        self.seeked.emit(self.playhead)

    def set_playhead(self, seconds):
        self.playhead = max(0.0, min(float(seconds), self.total))
        self.update()

    def x_at(self, seconds):
        if self.total <= 0 or self.width() <= 1:
            return 0.0
        return seconds / self.total * (self.width() - 1)

    def time_at(self, x):
        if self.total <= 0 or self.width() <= 1:
            return 0.0
        return max(0.0, min(self.total, x / (self.width() - 1) * self.total))

    def _ticks(self):
        if self.total <= 0:
            return []
        target = self.total / max(1.0, self.width() / 90.0)
        for step in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800,
                     3600, 7200):
            if step >= target:
                break
        ticks = []
        t = 0.0
        while t < self.total:
            ticks.append(t)
            t += step
        return ticks

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        font = p.font()
        font.setFamily("Segoe UI")
        font.setPointSizeF(8.5)
        p.setFont(font)

        ruler = QRectF(0, self.RULER_TOP, w, self.RULER_H)
        p.setPen(QPen(QColor("#7d5bd6"), 1))
        p.setBrush(QColor("#2f2149"))
        p.drawRoundedRect(ruler.adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)

        ruler_path = QPainterPath()
        ruler_path.addRoundedRect(ruler, 8, 8)
        p.save()
        p.setClipPath(ruler_path)
        for t in self._ticks():
            x = self.x_at(t)
            p.setPen(QColor("#5c4a86"))
            p.drawLine(QPointF(x, ruler.bottom() - 6),
                       QPointF(x, ruler.bottom() - 1))
            if x + 52 < w:
                p.setPen(QColor("#cfc4ea"))
                p.drawText(QRectF(x + 5, ruler.top(), 70, ruler.height()),
                           Qt.AlignLeft | Qt.AlignVCenter, format_time(t, False))
        p.restore()

        strip = QRectF(0, self.STRIP_TOP, w, max(1.0, h - self.STRIP_TOP - 2))
        clip = QPainterPath()
        clip.addRoundedRect(strip, 8, 8)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#14181f"))
        p.drawPath(clip)

        if self.frames:
            p.save()
            p.setClipPath(clip)
            slot = w / len(self.frames)
            for i, image in enumerate(self.frames):
                target = QRectF(i * slot, strip.top(), slot, strip.height())
                scaled = image.scaled(
                    max(1, round(target.width())), max(1, round(target.height())),
                    Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                source = QRectF((scaled.width() - target.width()) / 2,
                                (scaled.height() - target.height()) / 2,
                                target.width(), target.height())
                p.drawImage(target, scaled, source)
                if i:
                    p.setPen(QPen(QColor(0, 0, 0, 120), 1))
                    p.drawLine(QPointF(i * slot, strip.top()),
                               QPointF(i * slot, strip.bottom()))
            p.restore()
        else:
            p.setPen(QColor("#4f586b"))
            p.drawText(strip, Qt.AlignCenter, "Loading preview…")

        x_start = self.x_at(self.start)
        x_end = self.x_at(self.end)
        p.save()
        p.setClipPath(clip)
        p.fillRect(QRectF(0, strip.top(), x_start, strip.height()),
                   QColor(0, 0, 0, 120))
        p.fillRect(QRectF(x_end, strip.top(), w - x_end, strip.height()),
                   QColor(0, 0, 0, 120))
        p.restore()

        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#2b3342"), 1))
        p.drawRoundedRect(strip.adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)

        # The kept range reads as a clip block: a bright edge, dimmed source
        # either side, and a handle on each edge that can drag back out.
        if x_end - x_start >= 4:
            selection = QRectF(x_start, strip.top(), x_end - x_start,
                               strip.height())
            p.setPen(QPen(QColor("#a06cff"), 2))
            p.drawRoundedRect(selection.adjusted(1, 1, -1, -1), 7, 7)

        for x, side in ((x_start, "start"), (x_end, "end")):
            active = side == self._drag or side == self._hover
            grip = QRectF(min(max(x - 6, 0), max(0, w - 12)),
                          strip.top() + 2, 12, strip.height() - 4)
            if active:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(160, 108, 255, 55))
                p.drawRoundedRect(grip.adjusted(-3, -2, 3, 2), 7, 7)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#c4b5fd" if active else "#8b5cf6"))
            p.drawRoundedRect(grip, 5, 5)
            p.setBrush(QColor("#ffffff"))
            for i in range(3):
                cy = grip.center().y() + (i - 1) * 5
                p.drawEllipse(QPointF(grip.center().x(), cy), 1.4, 1.4)

        # The exact edge time appears while the edge is hovered or dragged.
        for seconds, x, side in ((self.start, x_start, "start"),
                                 (self.end, x_end, "end")):
            active = side == self._drag or side == self._hover
            text = format_time(seconds, active)
            width = p.fontMetrics().horizontalAdvance(text) + 12
            bx = x - width - 8 if side == "start" else x + 8
            if bx < 4:
                bx = x + 16
            elif bx + width > w - 4:
                bx = x - width - 16
            pill = QRectF(min(max(bx, 4), max(4, w - width - 4)),
                          strip.top() + 4, width, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(11, 13, 17, 220))
            p.drawRoundedRect(pill, 6, 6)
            p.setPen(QColor("#e6e9f0" if active else "#c3cad8"))
            p.drawText(pill, Qt.AlignCenter, text)

        if self._drag not in ("start", "end"):
            x = self.x_at(self.playhead)
            p.setPen(QPen(QColor("#ffffff"), 2))
            p.drawLine(QPointF(x, 20), QPointF(x, h))
            label = format_time(self.playhead, False)
            width = p.fontMetrics().horizontalAdvance(label) + 14
            bubble = QRectF(min(max(x - width / 2, 0), max(0, w - width)),
                            2, width, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#ffffff"))
            p.drawRoundedRect(bubble, 5, 5)
            p.setPen(QColor("#14181f"))
            p.drawText(bubble, Qt.AlignCenter, label)

        if self.split_at is not None:
            sx = self.x_at(self.split_at)
            p.setPen(QPen(QColor("#ffd166"), 2, Qt.DashLine))
            p.drawLine(QPointF(sx, self.RULER_TOP), QPointF(sx, h))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#ffd166"))
            p.drawEllipse(QPointF(sx, self.RULER_TOP + 3), 3, 3)

        # The duration sits on the clip like Filmora's timeline label.
        if x_end - x_start > 120:
            text = f"{self.end - self.start:.1f} s"
            width = p.fontMetrics().horizontalAdvance(text) + 16
            pill = QRectF((x_start + x_end - width) / 2,
                          strip.bottom() - 24, width, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(11, 13, 17, 200))
            p.drawRoundedRect(pill, 6, 6)
            p.setPen(QColor("#d8c7ff"))
            p.drawText(pill, Qt.AlignCenter, text)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or self.total <= 0:
            return
        x = event.position().x()
        on_strip = event.position().y() >= self.STRIP_TOP
        if on_strip and self.split_at is not None and self.split_base is not None:
            seconds = self.time_at(x)
            if (self.keep_side == "right"
                    and self.split_base[0] <= seconds < self.split_at):
                self.keep("left")
                return
            if (self.keep_side == "left"
                    and self.split_at < seconds <= self.split_base[1]):
                self.keep("right")
                return
        ds = abs(x - self.x_at(self.start))
        de = abs(x - self.x_at(self.end))
        if on_strip and ds <= 11 and ds <= de:
            self._drag = "start"
            self._grab = x - self.x_at(self.start)
            self._move_handle(x - self._grab)
        elif on_strip and de <= 11:
            self._drag = "end"
            self._grab = x - self.x_at(self.end)
            self._move_handle(x - self._grab)
        else:
            self._drag = "playhead"
            self._scrub(x)
        self._hover = self._drag if self._drag in ("start", "end") else None
        self.setCursor(Qt.SizeHorCursor if self._hover
                       else Qt.PointingHandCursor)
        self.update()

    def mouseMoveEvent(self, event):
        if self.total <= 0:
            return
        x = event.position().x()
        if self._drag:
            self.setCursor(Qt.SizeHorCursor if self._drag in ("start", "end")
                           else Qt.PointingHandCursor)
            if self._drag == "playhead":
                self._scrub(x)
            else:
                self._move_handle(x - self._grab)
            return
        ds = abs(x - self.x_at(self.start))
        de = abs(x - self.x_at(self.end))
        on_strip = event.position().y() >= self.STRIP_TOP
        if on_strip and ds <= 11 and ds <= de:
            edge = "start"
        elif on_strip and de <= 11:
            edge = "end"
        else:
            edge = None
        if edge != self._hover:
            self._hover = edge
            self.update()
        self.setCursor(Qt.SizeHorCursor if edge else Qt.PointingHandCursor)

    def mouseReleaseEvent(self, event):
        self._drag = None
        self._grab = 0.0
        self.update()

    def leaveEvent(self, event):
        if self._hover is not None:
            self._hover = None
            self.update()
        super().leaveEvent(event)

    def _move_handle(self, x):
        self.drop_split()
        seconds = self.time_at(x)
        if self._drag == "start":
            self.start = min(seconds, self.end)
            self.playhead = self.start
        else:
            self.end = max(seconds, self.start)
            self.playhead = self.end
        self.changed.emit(self.start, self.end)
        self.seeked.emit(self.playhead)
        self.update()

    def _scrub(self, x):
        self.playhead = self.time_at(x)
        self.seeked.emit(self.playhead)
        self.update()


class TrimDialog(QDialog):
    """A filmstrip timeline: drag the handles, preview, then copy the range."""

    def __init__(self, path, total, parent=None):
        super().__init__(parent)
        self.setObjectName("trimDialog")
        self.setWindowTitle("Trim clip")
        self.setWindowIcon(app_icon())
        self.setWindowModality(Qt.WindowModal)
        self.resize(940, 720)
        self.setMinimumSize(780, 620)
        self.path = path
        self.total = max(float(total), 0.0)
        self.start_seconds = 0.0
        self.end_seconds = self.total if self.total > 0 else None
        self._last_tick = 0.0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(10)

        title = QLabel("Trim clip")
        title.setObjectName("pageTitle")
        lay.addWidget(title)
        name = QLabel(path.name)
        name.setObjectName("clipMeta")
        name.setTextFormat(Qt.PlainText)
        lay.addWidget(name)

        self.preview = PreviewCanvas()
        lay.addWidget(self.preview, 1)

        controls = QHBoxLayout()
        controls.setSpacing(10)
        self.split = QPushButton("Split")
        self.split.setObjectName("setOpen")
        self.split.setToolTip("Split at the playhead, then click the part to keep")
        self.split.clicked.connect(self.split_here)
        controls.addWidget(self.split)
        controls.addStretch(1)
        self.play = QPushButton("▶")
        self.play.setObjectName("playBtn")
        self.play.setFixedSize(34, 34)
        self.play.setCursor(Qt.PointingHandCursor)
        self.play.setToolTip("Play the selected range")
        self.play.clicked.connect(self.toggle_play)
        controls.addWidget(self.play)
        self.clock = QLabel()
        self.clock.setObjectName("trimClock")
        controls.addWidget(self.clock)
        controls.addStretch(1)
        set_start = QPushButton("Set start here")
        set_start.setObjectName("trimMark")
        set_start.setToolTip("Start the clip at the playhead (I)")
        set_start.clicked.connect(self.set_start_here)
        set_end = QPushButton("Set end here")
        set_end.setObjectName("trimMark")
        set_end.setToolTip("End the clip at the playhead (O)")
        set_end.clicked.connect(self.set_end_here)
        controls.addWidget(set_start)
        controls.addWidget(set_end)
        lay.addLayout(controls)

        self.timeline = TrimTimeline(self.total)
        self.timeline.setEnabled(self.total > 0)
        self.timeline.changed.connect(self._range_changed)
        self.timeline.seeked.connect(self._seeked)
        lay.addWidget(self.timeline)

        summary = QHBoxLayout()
        summary.setSpacing(8)
        self.in_pill = QLabel()
        self.in_pill.setObjectName("trimIn")
        self.out_pill = QLabel()
        self.out_pill.setObjectName("trimOut")
        self.selected = QLabel()
        self.selected.setObjectName("trimDur")
        summary.addWidget(self.in_pill)
        summary.addWidget(self.out_pill)
        summary.addWidget(self.selected)
        summary.addStretch(1)
        lay.addLayout(summary)

        self.hint = QLabel()
        self.hint.setObjectName("rowValue")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("setOpen")
        cancel.clicked.connect(self.reject)
        trim = QPushButton("Trim")
        trim.setObjectName("trimGo")
        trim.setDefault(True)
        trim.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(trim)
        lay.addLayout(buttons)

        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)
        for key, slot in (("I", self.set_start_here), ("O", self.set_end_here)):
            QShortcut(QKeySequence(key), self).activated.connect(slot)

        self.loader = _PreviewLoader(path, self)
        self.loader.frame_ready.connect(self._show_still)
        self.player = _Player(path, video_size(path), self)
        self.player.frame_ready.connect(self._show_play_frame)
        self.player.finished.connect(self._play_finished)
        self.strip = _StripLoader(path, self.total, STRIP_FRAMES, self)
        self.strip.ready.connect(self.timeline.set_frames)
        cached_frames = load_strip(path)
        if cached_frames:
            self.timeline.set_frames(cached_frames)
        placeholder = cached_thumbnail(path)
        if placeholder is not None:
            self.preview.set_image(placeholder)
        elif cached_frames:
            self.preview.set_image(cached_frames[0])
        if self.total > 0:
            if not cached_frames:
                self.strip.start()
            self.loader.request(0.0)
        self._range_changed(0.0, self.total)
        self._update_clock()

    def _range_changed(self, start, end):
        self.in_pill.setText(f"IN  {format_time(start)}")
        self.out_pill.setText(f"OUT {format_time(end)}")
        self.selected.setText(f"LENGTH {end - start:.1f} s")
        self.split.setText("Unsplit" if self.timeline.split_at is not None
                           else "Split")
        if self.timeline.split_at is None:
            self.hint.setText(
                "Drag a clip edge to trim, or drag it back out to restore. "
                "Pause on a frame and press I / O to mark it. Cuts land on the "
                "nearest keyframe (up to 2 s); video and audio are copied "
                "unchanged.")
        else:
            kept = "right" if self.timeline.keep_side == "right" else "left"
            other = "left" if kept == "right" else "right"
            self.hint.setText(
                f"The {kept} part is kept; click the dimmed {other} part to "
                "keep that instead. Video and audio are copied unchanged.")
        self._update_clock()

    def split_here(self):
        if self.timeline.split_at is not None:
            self.timeline.clear_split()
            return
        if not self.timeline.set_split(self.timeline.playhead):
            self._warn("Move the playhead inside the selection first.")

    def _seeked(self, seconds):
        self._stop_playback()
        self.timeline.set_playhead(seconds)
        self._update_clock()
        self.loader.request(seconds)

    def _stop_playback(self):
        self.timer.stop()
        self.player.stop()
        self.play.setText("▶")

    def set_start_here(self):
        self.timeline.set_range(min(self.timeline.playhead, self.timeline.end),
                                self.timeline.end)
        self._range_changed(self.timeline.start, self.timeline.end)
        self._seeked(self.timeline.playhead)

    def set_end_here(self):
        self.timeline.set_range(self.timeline.start,
                                max(self.timeline.playhead, self.timeline.start))
        self._range_changed(self.timeline.start, self.timeline.end)
        self._seeked(self.timeline.playhead)

    def _play_from(self):
        """Start inside the selection, like Filmora's clip preview."""
        start, end = self.timeline.start, self.timeline.end
        playhead = self.timeline.playhead
        if playhead < start or playhead >= end - 0.05:
            return start
        return playhead

    def toggle_play(self):
        if self.timer.isActive():
            self._stop_playback()
            self.loader.request(self.timeline.playhead)
            return
        if self.total <= 0 or self.timeline.end - self.timeline.start < 0.05:
            return
        seconds = self._play_from()
        self.timeline.set_playhead(seconds)
        self._last_tick = time.monotonic()
        self.timer.start()
        self.play.setText("❚❚")
        self.player.start(seconds)
        self._update_clock()

    def _tick(self):
        now = time.monotonic()
        seconds = self.timeline.playhead + now - self._last_tick
        self._last_tick = now
        stop_at = min(self.timeline.total, self.timeline.end)
        if seconds >= stop_at:
            seconds = stop_at
            self._stop_playback()
            self.loader.request(stop_at)
        self.timeline.set_playhead(seconds)
        self._update_clock()

    def _play_finished(self):
        if self.timer.isActive():
            self.timer.stop()
            self.play.setText("▶")

    def _update_clock(self):
        self.clock.setText(f"{format_time(self.timeline.playhead, False)} / "
                           f"{format_time(self.timeline.total, False)}")

    def _show_still(self, seconds, image):
        if not self.timer.isActive() and abs(seconds - self.timeline.playhead) <= 0.5:
            self.preview.set_image(image)

    def _show_play_frame(self, seconds, image):
        if self.timer.isActive():
            self.preview.set_image(image)

    def accept(self):
        start, end = self.timeline.start, self.timeline.end
        if self.total <= 0 or end - start < 0.05:
            self._warn("Drag the handles or press I / O to pick a range first.")
            return
        self.start_seconds, self.end_seconds = start, end
        super().accept()

    def done(self, result):
        self.timer.stop()
        self.loader.stop()
        self.player.stop()
        super().done(result)

    def _warn(self, message):
        QMessageBox(QMessageBox.Warning, "Check the time", message,
                    QMessageBox.Ok, self).exec()


class ClipRow(QWidget):
    open_failed = Signal(str)

    def __init__(self, path, on_delete, confirm=None, trim_done=None):
        super().__init__()
        self.path = path
        self._on_delete = on_delete
        self._confirm = confirm
        self._trim_done = trim_done
        self.open_failed.connect(self._open_failed)
        self.pending = ".part." in path.name
        self.shot = path.suffix.lower() == ".png"
        stem = path.stem.removesuffix(".part")
        self.buffer = not self.shot and stem.endswith("_replay")
        self.setObjectName("shotRow" if self.shot else
                            "bufferRow" if self.buffer else "recordRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(THUMB_H + 20)
        self.setCursor(Qt.ArrowCursor if self.pending
                       else Qt.PointingHandCursor)

        self._opened_at = 0.0
        self._hover = 0.0
        self._press = 0.0
        self._lift = 0
        self._wash = QWidget(self)
        self._wash.setObjectName("shotWash" if self.shot else
                                 "bufferWash" if self.buffer else "recordWash")
        self._wash.setAttribute(Qt.WA_StyledBackground, True)
        self._wash.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._wash_fx = QGraphicsOpacityEffect(self._wash)
        self._wash_fx.setOpacity(0.68)
        self._wash.setGraphicsEffect(self._wash_fx)
        self._wash.setGeometry(0, 0, self.width(), self.height())

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.valueChanged.connect(self._set_hover)
        self._press_anim = QVariantAnimation(self)
        self._press_anim.setDuration(200)
        self._press_anim.setEasingCurve(QEasingCurve.Linear)
        self._press_anim.setStartValue(0.0)
        self._press_anim.setEndValue(1.0)
        self._press_anim.valueChanged.connect(self._press_tick)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 10, 14, 10)
        lay.setSpacing(14)
        self._lay = lay

        thumb = QLabel()
        thumb.setObjectName("clipThumb")
        thumb.setFixedSize(THUMB_W, THUMB_H)
        thumb.setStyleSheet("background: #14181f; border-radius: 12px;")
        thumb.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._thumb = thumb
        lay.addWidget(thumb)

        text = QVBoxLayout()
        text.setSpacing(4)
        name = QLabel(stem)
        name.setObjectName("clipName")
        # A filename is untrusted text; never let it render as rich text.
        name.setTextFormat(Qt.PlainText)
        name.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        meta = QLabel()
        meta.setObjectName("clipMeta")
        meta.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        st = path.stat()
        when = time.strftime("%H:%M", time.localtime(st.st_mtime))
        size = size_text(st.st_size)
        label = ("Screenshot" if self.shot else
                 "Replay" if self.buffer else "Recording")
        self._meta = meta
        self._label = label
        self._size = size
        self._when = when
        if self.pending:
            meta.setText(f"{label}  ·  Saving…")
        elif self.shot:
            meta.setText(f"Screenshot  ·  {size}  ·  {when}")
        elif self.buffer:
            meta.setText(f"Replay  ·  {size}  ·  {when}")
        else:
            meta.setText(f"Recording  ·  {size}  ·  {when}")
        text.addStretch(1)
        text.addWidget(name)
        text.addWidget(meta)
        text.addStretch(1)
        lay.addLayout(text, 1)

        badge = QLabel()
        badge.setObjectName("shotBadge" if self.shot else
                             "bufferBadge" if self.buffer else "recordBadge")
        badge.setFixedSize(24, 24)
        badge.setAlignment(Qt.AlignCenter)
        badge.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        if self.shot:
            badge.setPixmap(camera_pixmap(13))
        elif self.buffer:
            badge.setPixmap(replay_pixmap(13))
        else:
            badge.setPixmap(record_pixmap(13))
        tag = QLabel(label)
        tag.setObjectName("shotTag" if self.shot else
                          "bufferTag" if self.buffer else "recordTag")
        tag.setFixedHeight(24)
        tag.setAlignment(Qt.AlignCenter)
        tag.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        if self.pending:
            self.setToolTip(f"{label}  ·  saving, please wait")
            self.setAccessibleName(f"{label}: {stem}")
            self.setAccessibleDescription(
                "Saving the clip; it will open when ready")
        else:
            self.setToolTip(f"{label}  ·  double-click to open")
            self.setAccessibleName(f"{label}: {path.name}")
            self.setAccessibleDescription(
                f"{size}  ·  saved {when}  ·  double-click to open")
        lay.addWidget(tag, 0, Qt.AlignTop)
        lay.addWidget(badge, 0, Qt.AlignTop)

        remove = QPushButton()
        remove.setObjectName("del")
        remove.setIcon(trash_icon())
        remove.setIconSize(QSize(18, 18))
        remove.setFixedSize(34, 30)
        remove.setCursor(Qt.PointingHandCursor)
        remove.setToolTip("Delete screenshot (moves it to the Recycle Bin)"
                          if self.shot else
                          "Delete clip (moves it to the Recycle Bin)")
        remove.setAccessibleName("Delete screenshot" if self.shot
                                 else "Delete clip")
        remove.clicked.connect(self._delete)
        if self.pending:
            remove.setEnabled(False)
            remove.setToolTip("Available when the save finishes")
        lay.addWidget(remove)
        self._wash.lower()

        if not self.pending:
            loader = thumbnail_loader()
            loader.ready.connect(self._thumb_loaded)
            loader.request(path)
            if not self.shot:
                strip_cache().request(path)

    def _thumb_loaded(self, path, png, seconds):
        if path != str(self.path):
            return
        if png:
            pm = QPixmap(png).scaled(THUMB_W, THUMB_H,
                                     Qt.KeepAspectRatioByExpanding,
                                     Qt.SmoothTransformation)
            if not pm.isNull():
                self._thumb.setPixmap(rounded(pm))
                self._thumb.setStyleSheet("background: transparent;")
        if not self.shot and not self.pending and seconds > 0:
            self._meta.setText(f"{self._label}  ·  {clock(seconds)}  ·  "
                               f"{self._size}  ·  {self._when}")

    def resizeEvent(self, event):
        self._wash.setGeometry(self.rect())
        super().resizeEvent(event)

    def enterEvent(self, event):
        self._animate_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        # Moving onto the delete button sends the row a leave event; keep the
        # hover state while the pointer is still inside the row.
        if self._pointer_inside():
            return
        self._animate_hover(0.0)
        super().leaveEvent(event)

    def _pointer_inside(self):
        return self.rect().contains(self.mapFromGlobal(QCursor.pos()))

    def _animate_hover(self, target):
        if abs(self._hover - target) < 0.001:
            return
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover)
        self._hover_anim.setEndValue(target)
        self._hover_anim.setDuration(180 if target else 240)
        self._hover_anim.setEasingCurve(QEasingCurve.OutQuart)
        self._hover_anim.start()

    def _set_hover(self, value):
        self._hover = float(value)
        self._apply_visuals()

    def _press_tick(self, value):
        # Sine pulse: eases in and out instead of snapping to the peak.
        self._set_press(math.sin(math.pi * float(value)))

    def _set_press(self, value):
        self._press = float(value)
        self._apply_visuals()

    def _apply_visuals(self):
        # QSS paints the hover tint; rest is the same tint at 68% opacity, so
        # one animation crossfades the whole glass effect.
        opacity = 0.68 + 0.32 * self._hover - 0.10 * self._press
        self._wash_fx.setOpacity(max(0.0, min(1.0, opacity)))
        lift = round(2 * self._hover - 3 * self._press)
        if lift != self._lift:
            self._lift = lift
            self._lay.setContentsMargins(10, 10 - lift, 14, 10 + lift)

    def _delete(self):
        if self.pending:
            return
        if self._confirm and not self._confirm(self.path):
            return
        if recycle(self.path):
            self._on_delete()
        else:
            self.setToolTip("Could not delete - is the clip open in a player?")

    def context_menu(self):
        menu = QMenu(self)
        play = menu.addAction("Play")
        play.setEnabled(not self.pending)
        play.triggered.connect(self._open)
        trim = menu.addAction("Trim…")
        trim.setEnabled(not self.pending and not self.shot)
        # Let the menu close before the dialog opens.
        trim.triggered.connect(lambda: QTimer.singleShot(0, self._trim))
        reveal = menu.addAction("Open file location")
        reveal.setEnabled(not self.pending)
        reveal.triggered.connect(self._reveal)
        menu.addSeparator()
        delete = menu.addAction("Delete")
        delete.setEnabled(not self.pending)
        delete.triggered.connect(self._delete)
        return menu

    def contextMenuEvent(self, event):
        self.context_menu().exec(event.globalPos())
        event.accept()

    def _reveal(self):
        try:
            subprocess.Popen(explorer_select_command(self.path))
        except Exception as e:
            self.open_failed.emit(str(e))

    def _trim(self):
        if self.pending or self.shot or self._trim_done is None:
            return
        dialog = TrimDialog(self.path, duration(self.path), self)
        if dialog.exec() != QDialog.Accepted:
            return
        out = trim_path(self.path)
        threading.Thread(
            target=self._run_trim,
            args=(dialog.start_seconds, dialog.end_seconds, out),
            daemon=True).start()

    def _run_trim(self, start, end, out):
        saved = trim_clip(self.path, start, end, out)
        try:
            # Studio owns this signal, so a refresh that replaces this row
            # cannot drop the result.
            self._trim_done.emit(str(self.path), str(saved) if saved else "")
        except RuntimeError:
            pass  # the window is closing

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._open()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _open(self):
        if self.pending:
            return
        # ShellExecute can stall for a moment; keep it off the UI thread and
        # give the row a press animation immediately.
        now = time.monotonic()
        if now - self._opened_at < 1.0:
            return
        self._opened_at = now
        self._press_anim.stop()
        self._press_anim.start()
        threading.Thread(target=self._launch, daemon=True).start()

    def _launch(self):
        try:
            os.startfile(self.path)
        except Exception as e:
            self.open_failed.emit(str(e))

    def _open_failed(self, message):
        box = QMessageBox(QMessageBox.Warning, "Could not open",
                          f"{self.path.name}\n\n{message}",
                          QMessageBox.Ok)
        box.setTextFormat(Qt.PlainText)
        box.exec()


class Studio(QMainWindow):
    trim_done = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Fragloop Studio")
        self.setWindowIcon(app_icon())
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(760, 520)
        self.trim_done.connect(self.trim_result)
        self.settings = QSettings("Fragloop", "Studio")
        try:
            self.replay_seconds = min(900, max(60, int(
                self.settings.value("replay_seconds", 300))))
        except (TypeError, ValueError):
            self.replay_seconds = 300
        if (not self.settings.value("remember_geometry", True, bool)
                or not self.restoreGeometry(
                    self.settings.value("geometry", QByteArray()))):
            self.resize(1000, 700)
        self._seen = None
        self._window_styled = False
        self.settings_dialog = None
        self.settings_shortcut = QShortcut(QKeySequence("Ctrl+,"), self)
        self.settings_shortcut.activated.connect(self.open_settings)
        QApplication.instance().installEventFilter(self)

        root = Panel()
        self.root = root
        self.setCentralWidget(root)
        root.set_alpha(self.settings.value("opacity", 95, int))
        root.set_grain(self.settings.value("grain", True, bool))
        outer = QVBoxLayout(root)
        outer.setContentsMargins(24, 22, 24, 20)
        outer.setSpacing(18)

        header = Header(self)
        head = QHBoxLayout(header)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(11)
        title = QLabel("Fragloop")
        title.setObjectName("title")
        head.addWidget(Logo(30))
        head.addWidget(title)
        head.addStretch(1)
        gear = QPushButton()
        gear.setObjectName("winbtn")
        gear.setIcon(QIcon(gear_pixmap(20)))
        gear.setIconSize(QSize(20, 20))
        gear.setToolTip("Settings (Ctrl+,)")
        gear.setAccessibleName("Settings")
        gear.setFixedSize(36, 32)
        gear.setCursor(Qt.PointingHandCursor)
        gear.clicked.connect(self.open_settings)
        head.addWidget(gear)
        for text, tip, slot, name in (
                ("\u2212", "Minimize", self.showMinimized, "winbtn"),
                ("\u25a1", "Maximize", self.toggle_max, "winbtn"),
                ("", "Close", self.close, "winbtnClose")):
            btn = CloseDot(self) if name == "winbtnClose" else QPushButton(text)
            btn.setObjectName(name)
            btn.setToolTip(tip)
            btn.setFixedSize(36, 32)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(slot)
            head.addWidget(btn)
        outer.addWidget(header)

        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedHeight(1)
        outer.addWidget(divider)

        self.count = QLabel()
        self.count.setObjectName("count")
        outer.addWidget(self.count)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.host = QWidget()
        self.host.setObjectName("clipHost")
        self.list = QVBoxLayout(self.host)
        self.list.setContentsMargins(0, 0, 6, 0)
        self.list.setSpacing(10)
        self.list.addStretch(1)
        self.scroll.setWidget(self.host)
        outer.addWidget(self.scroll, 1)

        self.empty = QWidget()
        el = QVBoxLayout(self.empty)
        el.setSpacing(6)
        el.addStretch(1)
        el.addWidget(Logo(54), 0, Qt.AlignHCenter)
        el.addSpacing(4)
        t = QLabel("No clips yet")
        t.setObjectName("emptyTitle")
        t.setAlignment(Qt.AlignCenter)
        el.addWidget(t)
        el.addStretch(1)
        outer.addWidget(self.empty, 1)

        foot = QHBoxLayout()
        foot.addStretch(1)
        ver = QLabel(f"v{APP_VERSION}")
        ver.setObjectName("version")
        foot.addWidget(ver)
        outer.addLayout(foot)

        for folder in (SHOT_DIR, REPLAY_DIR, RECORD_DIR):
            folder.mkdir(parents=True, exist_ok=True)
        watch = [str(folder) for folder in CAPTURE_DIRS if folder.is_dir()]
        self.watcher = QFileSystemWatcher(watch, self)
        self.watcher.directoryChanged.connect(self.refresh)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        if self.settings.value("always_on_top", False, bool):
            self.set_always_on_top(True)
        if self._window_styled:
            return
        self._window_styled = True
        hwnd = int(self.winId())
        try:
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), 33,
                ctypes.byref(ctypes.c_int(2)), 4)   # DWMWCP_ROUND
        except (AttributeError, OSError):
            pass

    def open_settings(self):
        if self.settings_dialog is None:
            self.settings_dialog = Settings(self)
            dlg = self.settings_dialog
            center = self.frameGeometry().center()
            dlg.move(center.x() - dlg.width() // 2,
                     center.y() - dlg.height() // 2)
        dlg = self.settings_dialog
        dlg.refresh_mic()  # the tray toggle can change it while hidden
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def set_replay_seconds(self, seconds):
        self.replay_seconds = seconds

    def set_always_on_top(self, on):
        try:
            ctypes.windll.user32.SetWindowPos(
                ctypes.c_void_p(int(self.winId())),
                ctypes.c_void_p(-1 if on else -2), 0, 0, 0, 0,
                0x0001 | 0x0002 | 0x0010)
        except (AttributeError, OSError):
            pass

    def trim_result(self, source, saved):
        if not saved:
            box = QMessageBox(QMessageBox.Warning, "Could not trim",
                              f"Could not trim {Path(source).name}.\n\n"
                              "Is the clip open in a player?",
                              QMessageBox.Ok, self)
            box.setTextFormat(Qt.PlainText)
            box.exec()
            return
        out = Path(saved)
        box = QMessageBox(QMessageBox.Information, "Clip trimmed",
                          f"Saved {out.name}", QMessageBox.Ok, self)
        box.setTextFormat(Qt.PlainText)
        box.setInformativeText("Video and audio were copied unchanged.")
        show = box.addButton("Show in folder", QMessageBox.ActionRole)
        box.exec()
        if box.clickedButton() is show:
            try:
                subprocess.Popen(explorer_select_command(out))
            except OSError:
                pass
        self.refresh()

    def confirm_delete(self, path):
        if not self.settings.value("confirm_delete", True, bool):
            return True
        box = QMessageBox(self)
        box.setWindowTitle("Delete clip")
        box.setText(f"Move {path.name} to the Recycle Bin?")
        box.setTextFormat(Qt.PlainText)
        box.setIcon(QMessageBox.Question)
        yes = box.addButton("Delete", QMessageBox.YesRole)
        cancel = box.addButton("Cancel", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is yes

    def toggle_max(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def eventFilter(self, obj, event):
        if (event.type() == QEvent.MouseButtonPress
                and event.button() == Qt.LeftButton
                and isinstance(obj, QWidget) and obj.window() is self
                and not self.isMaximized()):
            pos = event.globalPosition().toPoint() - self.pos()
            edges = Qt.Edges()
            if pos.x() <= 6:
                edges |= Qt.LeftEdge
            if pos.x() >= self.width() - 6:
                edges |= Qt.RightEdge
            if pos.y() <= 6:
                edges |= Qt.TopEdge
            if pos.y() >= self.height() - 6:
                edges |= Qt.BottomEdge
            if edges:
                self.windowHandle().startSystemResize(edges)
                return True
        return super().eventFilter(obj, event)

    def clips(self):
        found = []
        paths = []
        for folder in CAPTURE_DIRS:
            if folder.is_dir():
                paths.extend(folder.iterdir())
        for p in paths:
            if not p.is_file():
                continue
            suffix = p.suffix.lower()
            if suffix not in (".mp4", ".mkv", ".png"):
                continue
            try:
                mtime = p.stat().st_mtime
            except OSError:
                continue
            if ".part." in p.name:
                # A save in progress is shown at once as "Saving…". Ignore
                # screenshot parts (gone in a blink) and crashed leftovers.
                if suffix == ".png" or time.time() - mtime > PART_MAX_AGE:
                    continue
            found.append((mtime, p))
        found.sort(key=lambda item: item[0],
                   reverse=self.settings.value("sort_newest", True, bool))
        return [p for _, p in found]

    def refresh(self):
        files = self.clips()
        key = (self.settings.value("sort_newest", True, bool),
               tuple((str(p), 0.0 if ".part." in p.name
                      else file_mtime(p)) for p in files))
        if key == self._seen:
            return
        self._seen = key

        while self.list.count() > 1:
            item = self.list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for path in files:
            try:
                row = ClipRow(path, self.refresh, self.confirm_delete,
                              self.trim_done)
            except OSError:
                continue  # deleted between the scan and the row build
            self.list.insertWidget(self.list.count() - 1, row)

        has = bool(files)
        self.scroll.setVisible(has)
        self.empty.setVisible(not has)
        if has:
            try:
                total = sum(p.stat().st_size for p in files)
            except OSError:
                total = 0
            self.count.setText(f"{len(files)} item{'s' if len(files) != 1 else ''}"
                               f"  ·  {size_text(total)}")
        else:
            self.count.setText("")

    def closeEvent(self, event):
        if self.settings.value("remember_geometry", True, bool):
            self.settings.setValue("geometry", self.saveGeometry())
        super().closeEvent(event)


def main():
    # One window only: a second launch focuses the open one instead of
    # adding a duplicate taskbar entry.
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW(None, False, "FragloopStudio")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        hwnd = ctypes.windll.user32.FindWindowW(None, "Fragloop Studio")
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        return

    app = QApplication([])
    app.setApplicationName("Fragloop")
    app.setStyleSheet(QSS)
    win = Studio()
    win.show()
    app.exec()


if __name__ == "__main__":
    main()
