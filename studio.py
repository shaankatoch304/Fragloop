"""Fragloop Studio - the window.

Shows what the recorder saved in Videos\\Fragloop, plus older clips left in
Videos\\Captures. Double-click a clip to play it.
"""
import ctypes
import hashlib
import json
import math
import os
import queue
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import mobile
import recorder
import updater
from PySide6.QtCore import (QByteArray, QEasingCurve, QEvent,
                            QFileSystemWatcher, QMimeData, QObject, QPointF,
                            QRect, QRectF, QSettings, QSize, Signal, Qt,
                            QTimer, QUrl, QVariantAnimation)
from PySide6.QtGui import (QColor, QCursor, QDrag, QGuiApplication, QIcon,
                           QImage, QImageReader, QKeySequence, QPainter,
                           QPainterPath, QPen, QPixmap, QPolygonF, QShortcut)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QCheckBox,
                               QComboBox, QDialog,
                               QFrame, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QMessageBox,
                               QProgressBar, QPushButton, QScrollArea,
                               QSizePolicy, QSlider,
                               QStackedWidget, QVBoxLayout, QWidget)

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
APP_VERSION = "1.2.3"
BITRATE_MIN, BITRATE_MAX = 20, 200
AUDIO_MBPS = 0.192
PROBE_TIMEOUT = 10          # seconds; a crafted file must not hang the window
TRIM_TIMEOUT = 600          # a re-encode must always finish or fail
MAX_IMAGE_BYTES = 128 * 2**20
MAX_IMAGE_PIXELS = 40_000_000
MAX_FRAME_H = 2160          # a crafted aspect ratio must not allocate a giant frame
PART_MAX_AGE = 30 * 60      # hide a .part left behind by a crashed save
RESIZE_MARGIN = 10          # frameless edges are grabbed from inside
INPUT_PROTOCOLS = ("-protocol_whitelist", "file,pipe")  # no remote inputs

QSS = """
QMainWindow { background: transparent; }
QWidget#root {
    background: #17181c;
    border: 1px solid #2b2e35;
    border-radius: 10px;
}
QLabel#title { color: #eceef2; font-family: "Segoe UI"; font-size: 15px; font-weight: 600; }
QLabel#versionTag { color: #6b717d; font-family: "Segoe UI"; font-size: 11px; }
QLabel#count { color: #9aa0ac; font-family: "Segoe UI"; font-size: 12px; }
QLabel#storageText { color: #9aa0ac; font-family: "Segoe UI"; font-size: 11.5px; }
QFrame#divider { background: #2b2e35; border: none; }
QPushButton#winbtn, QPushButton#winbtnClose {
    color: #9aa0ac; background: transparent; border: none;
    border-radius: 6px; font-family: "Segoe UI"; font-size: 16px;
}
QPushButton#winbtn:hover { background: #1d1f24; color: #eceef2; }
QPushButton#winbtn:pressed { background: #17181c; }
QPushButton#winbtnClose:hover { background: #3a2225; color: #ff9b92; }
QPushButton#winbtnClose:pressed { background: #2b1a1d; }
QWidget#prefs {
    background: #17181c; border: 1px solid #3a3e47;
    border-radius: 10px;
}
QLabel#prefsTitle { color: #eceef2; font-family: "Segoe UI"; font-size: 14px; font-weight: 600; }
QLabel#pageTitle { color: #eceef2; font-family: "Segoe UI"; font-size: 22px; font-weight: 650; }
QLabel#section { color: #6b717d; font-family: "Segoe UI"; font-size: 10.5px; font-weight: 600; }
QLabel#rowLabel { color: #eceef2; font-family: "Segoe UI"; font-size: 13px; }
QLabel#rowValue { color: #9aa0ac; font-family: "Segoe UI"; font-size: 11.5px; }
QLabel#keycap {
    color: #9aa0ac; background: #1d1f24; border: 1px solid #3a3e47;
    border-radius: 4px; padding: 3px 8px;
    font-family: "Consolas"; font-size: 11px;
}
QLabel#path { color: #9aa0ac; font-family: "Segoe UI"; font-size: 11.5px; }
QLabel#aboutName { color: #eceef2; font-family: "Segoe UI"; font-size: 20px; font-weight: 650; }
QLabel#aboutText { color: #9aa0ac; font-family: "Segoe UI"; font-size: 12px; }
QListWidget#nav {
    background: transparent; border: none;
    font-family: "Segoe UI"; font-size: 13px; outline: none;
}
QListWidget#nav::item { color: #9aa0ac; padding: 9px 12px; border-radius: 6px; }
QListWidget#nav::item:hover { background: #1d1f24; color: #eceef2; }
QListWidget#nav::item:selected {
    background: #1d1f24; color: #eceef2; border-left: 2px solid #e05a4f;
}
QFrame#navline { background: #2b2e35; border: none; }
QPushButton#setOpen, QPushButton#mobileBtn {
    color: #eceef2; background: #1d1f24; border: 1px solid #2b2e35;
    border-radius: 6px; padding: 6px 14px;
    font-family: "Segoe UI"; font-size: 12px;
}
QPushButton#setOpen:hover, QPushButton#mobileBtn:hover {
    background: #23262d; border-color: #3a3e47;
}
QPushButton#prefsClose {
    background: transparent; border: none; border-radius: 6px;
}
QPushButton#prefsClose:hover { background: #1d1f24; }
QSlider::groove:horizontal {
    height: 4px; background: #2b2e35; border-radius: 2px;
}
QSlider::sub-page:horizontal { background: #e05a4f; border-radius: 2px; }
QSlider::handle:horizontal {
    background: #eceef2; width: 12px; margin: -4px 0; border-radius: 6px;
}
QSlider::handle:horizontal:hover { background: #ffffff; }
QSlider::handle:horizontal:pressed { background: #c8cdd6; }
QPushButton#setOpen:focus, QComboBox:focus { border-color: #e05a4f; }
QCheckBox {
    color: #eceef2; font-family: "Segoe UI"; font-size: 13px; spacing: 8px;
}
QCheckBox::indicator {
    width: 15px; height: 15px; border: 1px solid #3a3e47;
    border-radius: 4px; background: #1d1f24;
}
QCheckBox::indicator:hover { border-color: #6b717d; }
QCheckBox::indicator:checked { background: #e05a4f; border-color: #e05a4f; }
QComboBox {
    color: #eceef2; background: #1d1f24; border: 1px solid #2b2e35;
    border-radius: 6px; padding: 5px 10px;
    font-family: "Segoe UI"; font-size: 12px;
}
QComboBox:hover { border-color: #3a3e47; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView {
    background: #1d1f24; color: #eceef2; border: 1px solid #3a3e47;
    selection-background-color: #2b2e35; outline: none;
}
QMessageBox { background: #17181c; }
QMessageBox QLabel { color: #eceef2; font-family: "Segoe UI"; font-size: 12px; }
QMessageBox QPushButton {
    color: #eceef2; background: #1d1f24; border: 1px solid #2b2e35;
    border-radius: 6px; padding: 6px 14px; min-width: 60px;
    font-family: "Segoe UI"; font-size: 12px;
}
QMessageBox QPushButton:hover { background: #23262d; border-color: #3a3e47; }
QPushButton#del {
    background: transparent; border: 1px solid transparent;
    border-radius: 6px; padding: 0;
}
QPushButton#del:hover { background: #1d1f24; border-color: #2b2e35; }
QPushButton#barBtn {
    color: #9aa0ac; background: #1d1f24; border: 1px solid #2b2e35;
    border-radius: 6px; padding: 5px 11px;
    font-family: "Segoe UI"; font-size: 12px;
}
QPushButton#barBtn:hover {
    background: #23262d; border-color: #3a3e47; color: #eceef2;
}
QPushButton#bulkDelete {
    color: #ff9b92; background: #1d1f24; border: 1px solid #2b2e35;
    border-radius: 6px; padding: 5px 11px;
    font-family: "Segoe UI"; font-size: 12px; font-weight: 600;
}
QPushButton#bulkDelete:hover { background: #2b2024; border-color: #e05a4f; }
QScrollArea { border: none; background: transparent; }
QWidget#qt_scrollarea_viewport { background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }
QWidget#clipHost { background: transparent; }
QWidget#shotRow, QWidget#bufferRow, QWidget#recordRow {
    background: #1d1f24;
    border: 1px solid #2b2e35;
    border-radius: 9px;
}
QFrame#clipFocus {
    background: transparent;
    border: 1px solid #e05a4f;
    border-radius: 9px;
}
QWidget#shotWash {
    background: rgba(232, 176, 75, 0.08);
    border: 1px solid rgba(232, 176, 75, 0.28);
    border-radius: 9px;
}
QWidget#bufferWash {
    background: rgba(165, 143, 232, 0.08);
    border: 1px solid rgba(165, 143, 232, 0.28);
    border-radius: 9px;
}
QWidget#recordWash {
    background: rgba(224, 90, 79, 0.08);
    border: 1px solid rgba(224, 90, 79, 0.28);
    border-radius: 9px;
}
QLabel#shotTag, QLabel#bufferTag, QLabel#recordTag {
    font-family: "Segoe UI"; font-size: 10.5px; font-weight: 600;
    padding: 0 8px; border-radius: 4px;
    background: rgba(18, 19, 22, 0.75); border: 1px solid #2b2e35;
}
QLabel#shotTag { color: #f2c983; }
QLabel#bufferTag { color: #c9b8ff; }
QLabel#recordTag { color: #ff9b92; }
QWidget#clipThumbBox { background: #121316; border: none; border-radius: 9px; }
QLabel#clipLen {
    color: #eceef2; background: rgba(18, 19, 22, 0.75);
    border: 1px solid #2b2e35; border-radius: 4px;
    font-family: "Consolas"; font-size: 10px;
}
QWidget#clipFoot { background: transparent; border: none; }
QLabel#clipName { color: #eceef2; font-family: "Segoe UI"; font-size: 12.5px; font-weight: 600; }
QLabel#clipMeta { color: #9aa0ac; font-family: "Segoe UI"; font-size: 11.5px; }
QPushButton#tabBtn {
    color: #9aa0ac; background: transparent; border: none;
    border-bottom: 2px solid transparent; border-radius: 0;
    padding: 0 13px; font-family: "Segoe UI"; font-size: 13px;
}
QPushButton#tabBtn:hover { color: #eceef2; }
QPushButton#tabBtn:checked { color: #eceef2; border-bottom-color: #e05a4f; }
QProgressBar#storageBar {
    background: #2b2e35; border: none; border-radius: 2px; max-height: 4px;
}
QProgressBar#storageBar::chunk { background: #e05a4f; border-radius: 2px; }
QLabel#phoneStatus { color: #9aa0ac; font-family: "Segoe UI"; font-size: 11.5px; }
QLabel#emptyTitle { color: #eceef2; font-family: "Segoe UI"; font-size: 15px; font-weight: 600; }
QLabel#emptyHint { color: #9aa0ac; font-family: "Segoe UI"; font-size: 12px; }
QLabel#version { color: #6b717d; font-family: "Segoe UI"; font-size: 11.5px; }
QScrollBar:vertical { background: transparent; width: 8px; }
QScrollBar::handle:vertical { background: #2b2e35; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QMenu {
    background: #1d1f24; color: #eceef2; border: 1px solid #3a3e47;
    border-radius: 6px; padding: 4px;
    font-family: "Segoe UI"; font-size: 12px;
}
QMenu::item { padding: 6px 18px 6px 12px; border-radius: 4px; }
QMenu::item:selected { background: #2b2e35; color: #ffffff; }
QDialog#trimDialog { background: #1c1c1c; }
QFrame#trimPlayer {
    background: #1c1c1c; border: none;
    border-bottom: 1px solid #2b2b2b;
}
QFrame#trimBar {
    background: #252525; border: none;
    border-bottom: 1px solid #333333;
}
QFrame#trimSep { background: #3a3a3a; border: none; }
QLabel#trimClock {
    color: #c8c8c8; font-family: "Consolas"; font-size: 11px;
}
QPushButton#playBtn {
    color: #f0f0f0; background: #2a2a2a; border: 1px solid #3a3a3a;
    border-radius: 4px; font-size: 11px; padding-bottom: 1px;
}
QPushButton#playBtn:hover { background: #333333; color: #ffffff; }
QPushButton#trimGo {
    color: #ffffff; background: #2f80ed; border: none;
    border-radius: 4px; padding: 0 20px;
    font-family: "Segoe UI"; font-size: 12px; font-weight: 600;
}
QPushButton#trimGo:hover { background: #3d8bf2; }
QPushButton#trimCancel {
    color: #d0d0d0; background: #2a2a2a; border: 1px solid #3a3a3a;
    border-radius: 4px; padding: 0 18px;
    font-family: "Segoe UI"; font-size: 12px;
}
QPushButton#trimCancel:hover { background: #333333; color: #ffffff; }
QPushButton#trimTool {
    color: #d8d8d8; background: transparent; border: none;
    border-radius: 4px; font-family: "Segoe UI Symbol"; font-size: 15px;
    padding: 0px;
}
QPushButton#trimTool:hover { background: #333333; color: #ffffff; }
QPushButton#trimTool:pressed { background: #3d3d3d; }
QPushButton#trimTool:disabled { color: #555555; }
QPushButton#trimSplit {
    color: #d8d8d8; background: transparent; border: none;
    border-radius: 4px; padding: 0 10px;
    font-family: "Segoe UI"; font-size: 11px;
}
QPushButton#trimSplit:hover { background: #333333; color: #ffffff; }
QPushButton#trimFit {
    color: #b0b0b0; background: transparent; border: none;
    border-radius: 4px; padding: 0 6px;
    font-family: "Segoe UI"; font-size: 10px;
}
QPushButton#trimFit:hover { background: #333333; color: #ffffff; }
QSlider#trimZoom::groove:horizontal {
    height: 3px; background: #3a3a3a; border-radius: 1px;
}
QSlider#trimZoom::sub-page:horizontal { background: #3a3a3a; }
QSlider#trimZoom::handle:horizontal {
    background: #e8e8e8; width: 9px; margin: -4px 0; border-radius: 4px;
}
QSlider#trimZoom::handle:horizontal:hover { background: #ffffff; }
QLabel#trimIn, QLabel#trimOut {
    color: #8ab4f8; font-family: "Consolas"; font-size: 11px;
}
QLabel#trimDur {
    color: #c8c8c8; font-family: "Consolas"; font-size: 11px;
}
QLabel#trimHint {
    color: #7a7a7a; font-family: "Segoe UI"; font-size: 10px;
}
QDialog#pairDialog { background: #17181c; }
QListWidget#pairList {
    background: #1d1f24; color: #eceef2; border: 1px solid #2b2e35;
    border-radius: 6px; padding: 4px; outline: none;
    font-family: "Segoe UI"; font-size: 12px;
}
QListWidget#pairList::item { padding: 7px 8px; border-radius: 4px; }
QListWidget#pairList::item:selected { background: #2b2e35; color: #eceef2; }
QLineEdit#pairInput {
    color: #eceef2; background: #1d1f24; border: 1px solid #2b2e35;
    border-radius: 6px; padding: 7px 10px;
    font-family: "Segoe UI"; font-size: 12px;
    selection-background-color: #2f5d9e;
}
QLineEdit#pairInput:focus { border-color: #e05a4f; }
QLabel#pairError {
    color: #ff9b92; font-family: "Segoe UI"; font-size: 11px;
}
QDialog#transferDialog { background: #17181c; }
QLabel#transferFile {
    color: #eceef2; font-family: "Segoe UI"; font-size: 12px;
}
QLabel#transferPercent {
    color: #eceef2; font-family: "Segoe UI"; font-size: 28px;
    font-weight: 650;
}
QLabel#transferMeta {
    color: #9aa0ac; font-family: "Segoe UI"; font-size: 11px;
}
QProgressBar#transferBar {
    background: #2b2e35; border: none; border-radius: 3px;
}
QProgressBar#transferBar::chunk {
    background: #2f80ed; border-radius: 3px;
}
QPushButton#updateBtn {
    color: #ff9b92; background: #1d1f24; border: 1px solid #e05a4f;
    border-radius: 6px; padding: 4px 12px;
    font-family: "Segoe UI"; font-size: 11.5px; font-weight: 600;
}
QPushButton#updateBtn:hover { background: #2b2024; }
QPushButton#updateBtn:pressed { background: #3a2428; }
QPushButton#updateBtn:disabled { background: #1d1f24; color: #6b717d; border-color: #2b2e35; }
QPushButton#updateBtn:focus { border-color: #ffb3aa; }
QDialog#updateDialog { background: #17181c; }
QLabel#updateStatus {
    color: #eceef2; font-family: "Segoe UI"; font-size: 12px;
}
QLabel#updatePercent {
    color: #eceef2; font-family: "Segoe UI"; font-size: 28px;
    font-weight: 650;
}
QLabel#updateError {
    color: #ff9b92; font-family: "Segoe UI"; font-size: 12px;
}
QProgressBar#updateBar {
    background: #2b2e35; border: none; border-radius: 3px;
}
QProgressBar#updateBar::chunk {
    background: #e05a4f; border-radius: 3px;
}
QPushButton#updateCancel {
    color: #eceef2; background: #1d1f24; border: 1px solid #2b2e35;
    border-radius: 6px; padding: 6px 14px;
    font-family: "Segoe UI"; font-size: 12px;
}
QPushButton#updateCancel:hover { background: #23262d; border-color: #3a3e47; }
QPushButton#updateCancel:disabled { color: #6b717d; }
"""


def _run(args):
    # Only stdout is read; discarding stderr stops a crafted file's error
    # flood from growing memory without bound.
    return subprocess.run(args, check=False, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True,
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
                    "format=duration", "-of", "csv=p=0",
                    *INPUT_PROTOCOLS, str(path)]).stdout
        value = float(out.strip())
    except Exception:
        return 0.0
    if not math.isfinite(value) or value < 0:
        return 0.0
    _durations[key] = value
    return value


def video_size(path):
    """Width and height of the first video stream; (0, 0) on failure."""
    try:
        out = _run([str(FFPROBE), "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "stream=width,height", "-of", "csv=p=0",
                    *INPUT_PROTOCOLS, str(path)]).stdout.strip()
        width, height = (int(part) for part in out.split(",")[:2])
        return (width, height) if width > 0 and height > 0 else (0, 0)
    except Exception:
        return (0, 0)


def fit_frame_height(width, src_w, src_h, limit=MAX_FRAME_H):
    """Height for `width`, capped so an extreme aspect ratio stays cheap."""
    if width <= 0 or src_w <= 0 or src_h <= 0:
        return 0
    height = max(2, round(width * src_h / src_w))
    height -= height % 2
    return min(height, limit - limit % 2)


def cover_rect(size, width, height):
    """Source rect that fills `width`x`height` without distortion (centre crop)."""
    if size.width() <= 0 or size.height() <= 0 or width <= 0 or height <= 0:
        return QRectF()
    ratio = width / height
    if size.width() / size.height() > ratio:
        crop_w = max(1, round(size.height() * ratio))
        return QRectF((size.width() - crop_w) / 2, 0, crop_w, size.height())
    crop_h = max(1, round(size.width() / ratio))
    return QRectF(0, (size.height() - crop_h) / 2, size.width(), crop_h)


def format_time(seconds, precise=True):
    """`m:ss.mmm` for the in/out pills, `m:ss` for the ruler and clock."""
    seconds = float(seconds)
    if not math.isfinite(seconds):
        seconds = 0.0
    ms = round(max(0.0, seconds) * 1000)
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    head = f"{hours}:{minutes:02d}" if hours else f"{minutes}"
    if precise:
        return f"{head}:{secs:02d}.{millis:03d}"
    return f"{head}:{secs:02d}"


def format_ruler(seconds):
    """Filmora-style `HH:MM:SS` labels; the trim itself stays second-based."""
    seconds = float(seconds)
    if not math.isfinite(seconds):
        seconds = 0.0
    total = round(max(0.0, seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def trim_path(path):
    """A free `_trim.mp4` name beside the source; a part file also counts."""
    out = path.with_name(path.stem + "_trim.mp4")
    n = 2
    while out.exists() or out.with_name(out.stem + ".part.mp4").exists():
        out = path.with_name(f"{path.stem}_trim_{n}.mp4")
        n += 1
    return out


def trim_args(src, start, end, out, codec="hevc", encoder="libx265", mbps=80):
    """Re-encode `src[start:end]` so the cut lands on the chosen frame.

    A stream copy can only start on a keyframe and hides the pre-roll behind
    an edit list; players that ignore it (VLC) show up to two seconds before
    the in point.
    """
    args = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{start:.3f}", *INPUT_PROTOCOLS, "-i", str(src)]
    if end is not None:
        args += ["-t", f"{end - start:.3f}"]
    args += ["-map", "0:v:0", "-map", "0:a?"]
    if codec == "h264":
        args += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
                 "-pix_fmt", "yuv420p"]
    else:
        args += recorder._encoder_args(mbps, encoder)
        args += ["-tag:v", "hvc1"]  # the tag QuickTime needs
    # Copying the audio would keep its own edit-list pre-roll and desync it
    # from the fresh video; one AAC pass at 192k is inaudible.
    args += ["-c:a", "aac", "-b:a", "192k", "-ac", "2",
             # passthrough keeps the recordings' millisecond-rounded stamps,
             # which ffmpeg bunches into bursts after -ss so video stutters
             # against smooth audio; cfr restores the source frame grid.
             "-fps_mode", "cfr", str(out)]
    return args


# shortcut: a saved clip is one contiguous trimmed range; excising a middle
# section into a single joined file is not offered yet.
def trim_clip(src, start, end, out):
    """Save the range as `out`; None when it failed."""
    if not math.isfinite(start) or start < 0:
        return None
    if end is not None and (not math.isfinite(end) or end <= start):
        return None
    part = out.with_name(out.stem + ".part.mp4")
    try:
        info = _run([str(FFPROBE), "-v", "error", "-select_streams", "v:0",
                     "-show_entries", "stream=codec_name,bit_rate",
                     "-of", "default=noprint_wrappers=1",
                     *INPUT_PROTOCOLS, str(src)]).stdout
    except Exception:
        info = ""
    codec = ""
    mbps = None
    for line in info.splitlines():
        key, _, value = line.partition("=")
        if key == "codec_name":
            codec = value.strip()
        elif key == "bit_rate":
            try:
                mbps = round(int(value) / 1_000_000)
            except ValueError:
                pass
    mbps = max(BITRATE_MIN,
               min(BITRATE_MAX, mbps or recorder._video_bitrate()))
    try:
        r = subprocess.run(
            trim_args(src, start, end, part, codec,
                      recorder._encoder(), mbps),
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=TRIM_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        # A killed ffmpeg can leave a partial file that blocks this name
        # forever; remove it before reporting the failure.
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    try:
        nonempty = r.returncode == 0 and part.stat().st_size > 0
    except OSError:
        nonempty = False
    if nonempty:
        try:
            os.replace(part, out)
            return out
        except OSError:
            # A player or scanner holding the chosen name must not lose the
            # finished trim; publish it beside that name instead.
            n = 2
            alt = out.with_name(f"{out.stem}_{n}.mp4")
            while (alt.exists()
                   or alt.with_name(alt.stem + ".part.mp4").exists()):
                n += 1
                alt = out.with_name(f"{out.stem}_{n}.mp4")
            try:
                os.replace(part, alt)
                return alt
            except OSError:
                pass
    try:
        part.unlink(missing_ok=True)
    except OSError:
        pass
    return None


def trim_clip_ranges(src, ranges):
    """Save every range as its own file; return the paths that succeeded."""
    saved = []
    for start, end in ranges:
        got = trim_clip(src, start, end, trim_path(src))
        if got is not None:
            saved.append(got)
    return saved


def extract_frame(path, seconds, width):
    """One accurate frame at `seconds`, scaled to `width`; None on failure."""
    try:
        r = subprocess.run(
            [str(FFMPEG), "-hide_banner", "-loglevel", "error",
             "-ss", f"{max(0.0, float(seconds)):.3f}",
             *INPUT_PROTOCOLS, "-i", str(path),
             "-frames:v", "1", "-an", "-sn",
             "-vf", (f"scale={int(width)}:{MAX_FRAME_H}:"
                     "force_original_aspect_ratio=decrease,format=rgb24"),
             "-f", "image2pipe", "-vcodec", "png", "-"],
            capture_output=True, check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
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


def _cache_prefix(path):
    """A stable per-file cache name; the tag keeps same-named captures apart."""
    tag = hashlib.sha1(os.path.normcase(str(path.resolve())).encode("utf-8"))
    return f"{path.stem}_{path.stat().st_mtime_ns}_{tag.hexdigest()[:8]}"


def strip_cache_path(path):
    """Where the cached filmstrip lives for this file version."""
    try:
        return THUMB_DIR / f"{_cache_prefix(path)}_strip.png"
    except OSError:
        return None


def _strip_cache_ok(dest):
    """A cached strip is reusable only when every frame slot decodes."""
    sheet = load_image(dest)
    if sheet is not None and sheet.width() >= STRIP_FRAMES:
        return True
    try:
        dest.unlink()
    except OSError:
        pass
    return False


def _strip_cache_ready(dest):
    """A cheap header check for the UI thread; the worker fully decodes."""
    size = QImageReader(str(dest)).size()
    return size.isValid() and size.width() >= STRIP_FRAMES


def load_strip(path):
    """The cached filmstrip frames, or [] when it has not been built yet."""
    dest = strip_cache_path(path)
    if dest is None or not dest.exists():
        return []
    sheet = load_image(dest)
    if sheet is None:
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
    if _strip_cache_ok(dest):
        return dest
    total = (duration_fn or duration)(path)
    width, height = (size_fn or video_size)(path)
    if total <= 0 or width <= 0 or height <= 0:
        return None
    frame_h = fit_frame_height(STRIP_WIDTH, width, height)
    if not frame_h:
        return None
    times = [total * (i + 0.5) / STRIP_FRAMES for i in range(STRIP_FRAMES)]
    frames = extract_frames(path, times, STRIP_WIDTH)
    if any(image is None for image in frames):
        return None
    sheet = QImage(STRIP_WIDTH * STRIP_FRAMES, frame_h, QImage.Format_RGB32)
    sheet.fill(0)
    p = QPainter(sheet)
    for i, image in enumerate(frames):
        p.drawImage(QRectF(i * STRIP_WIDTH, 0, STRIP_WIDTH, frame_h),
                    image, cover_rect(image.size(), STRIP_WIDTH, frame_h))
    p.end()
    try:
        THUMB_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    part = dest.with_suffix(".part.png")
    if not sheet.save(str(part), "PNG"):
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    try:
        os.replace(part, dest)
    except OSError:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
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


def _image_cache_ok(dest):
    """A cached image is reusable only while it still decodes."""
    if not dest.exists():
        return False
    if load_image(dest) is not None:
        return True
    try:
        dest.unlink()
    except OSError:
        pass
    return False


def thumbnail(path):
    """A frame 10% in, cached next to the app data."""
    try:
        prefix = _cache_prefix(path)
    except OSError:
        return None
    try:
        THUMB_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    shot = path.suffix.lower() == ".png"
    dest = THUMB_DIR / f"{prefix}{'_shot.png' if shot else '_v2.png'}"
    if not _image_cache_ok(dest):
        if shot:
            img = load_image(path)
            if img is None:
                return None
            img = img.copy(cover_rect(img.size(), THUMB_W * 2,
                                      THUMB_H * 2).toRect())
            img = img.scaled(THUMB_W * 2, THUMB_H * 2,
                             Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            part = dest.with_name(dest.stem + ".part.png")
            if not img.save(str(part)):
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass
                return None
            try:
                os.replace(part, dest)
            except OSError:
                # A locked cache folder must not hide a frame we just decoded.
                return part if part.exists() else None
        else:
            dur = duration(path)
            ss = dur * 0.1 if dur else 0.0
            part = dest.with_name(dest.stem + ".part.png")
            try:
                r = _run([str(FFMPEG), "-hide_banner", "-loglevel", "error",
                          "-y", "-ss", f"{ss:.2f}", *INPUT_PROTOCOLS,
                          "-i", str(path), "-frames:v", "1",
                          "-vf", (f"scale={THUMB_W * 2}:{MAX_FRAME_H}:"
                                  "force_original_aspect_ratio=decrease"),
                          str(part)])
                if r.returncode != 0:
                    raise OSError(f"ffmpeg exited {r.returncode}")
                if load_image(part) is None:
                    raise OSError("ffmpeg wrote no usable frame")
            except (OSError, subprocess.TimeoutExpired):
                # Never cache a partial frame: it would be reused for this clip.
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass
                return None
            try:
                os.replace(part, dest)
            except OSError:
                # The extraction finished, so the part is a usable frame.
                return part if part.exists() else None
    return dest if dest.exists() else None


def cached_thumbnail(path):
    """The library thumbnail if it is already cached; never runs ffmpeg."""
    try:
        prefix = _cache_prefix(path)
    except OSError:
        return None
    suffix = "_shot.png" if path.suffix.lower() == ".png" else "_v2.png"
    dest = THUMB_DIR / f"{prefix}{suffix}"
    if not dest.exists():
        return None
    return load_image(dest)


def _cache_names(path):
    """Every cache name this source version can produce."""
    try:
        prefix = _cache_prefix(path)
    except OSError:
        return ()
    return tuple(f"{prefix}{suffix}"
                 for suffix in ("_shot.png", "_v2.png", "_strip.png"))


def prune_thumb_cache():
    """Delete cached stills and strips whose source is gone or has changed."""
    live = set()
    for folder in CAPTURE_DIRS:
        try:
            sources = list(folder.iterdir())
        except OSError:
            continue
        for source in sources:
            if source.suffix.lower() in (".mp4", ".mkv", ".png"):
                live.update(_cache_names(source))
    try:
        cached = list(THUMB_DIR.iterdir())
    except OSError:
        return
    suffixes = ("_shot.png", "_v2.png", "_strip.png")
    for p in cached:
        if p.name.endswith(".part.png"):
            try:
                if time.time() - p.stat().st_mtime > PART_MAX_AGE:
                    p.unlink()
            except OSError:
                pass
            continue
        if p.name.endswith(suffixes) and p.name not in live:
            try:
                p.unlink()
            except OSError:
                pass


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
        if dest is None or _strip_cache_ready(dest):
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
    return format_time(seconds, precise=False)


def size_text(n):
    if n <= 0:
        return "0 KB"
    if n >= 2**30:
        return f"{n / 2**30:.2f} GB"
    if n >= 2**20:
        mb = round(n / 2**20)
        if mb < 1024:
            return f"{mb} MB"
        return f"{n / 2**30:.2f} GB"
    kb = round(n / 2**10)
    if kb < 1024:
        return f"{max(1, kb)} KB"
    return f"{n / 2**20:.0f} MB"


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def when_text(stamp, now=None):
    """A short local time; add the date once the clip is not from today."""
    try:
        then = time.localtime(stamp)
    except (OSError, OverflowError, ValueError):
        # NTFS stores dates before 1970 and Windows localtime rejects them.
        # A bad timestamp must not hide the clip from the library.
        return "Unknown date"
    current = time.localtime(now) if now is not None else time.localtime()
    clock = f"{then.tm_hour:02d}:{then.tm_min:02d}"
    if (then.tm_year, then.tm_yday) == (current.tm_year, current.tm_yday):
        return clock
    day = f"{then.tm_mday} {MONTHS[then.tm_mon - 1]}"
    if then.tm_year == current.tm_year:
        return f"{day} {clock}"
    return f"{day} {then.tm_year} {clock}"


def file_mtime(path):
    """The mtime, or 0 when the file vanished between listing and refresh."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def replay_length_text(seconds):
    minutes, sec = divmod(int(seconds), 60)
    if sec:
        return f"{minutes} min {sec} s"
    return "1 minute" if minutes == 1 else f"{minutes} minutes"


def replay_label(seconds):
    minutes, sec = divmod(int(seconds), 60)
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


def opacity_percent(value, default=95):
    """A saved panel opacity, kept inside the slider's range."""
    try:
        value = int(value)
    except (TypeError, ValueError):
        return default
    return min(100, max(75, value))


def restore_geometry(window, value):
    """Restore saved geometry; a corrupt INI value is not a geometry."""
    try:
        return window.restoreGeometry(value)
    except TypeError:
        return False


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


def recycle(paths):
    """Move files to the Recycle Bin, or ask before permanently deleting."""
    if isinstance(paths, (str, os.PathLike)):
        paths = [paths]
    else:
        paths = list(paths)
    if not paths:
        return True
    class Op(ctypes.Structure):
        _fields_ = [("hwnd", ctypes.c_void_p),
                    ("wFunc", ctypes.c_uint),
                    ("pFrom", ctypes.c_wchar_p),
                    ("pTo", ctypes.c_wchar_p),
                    ("fFlags", ctypes.c_ushort),
                    ("aborted", ctypes.c_int),
                    ("nameMappings", ctypes.c_void_p),
                    ("progress", ctypes.c_wchar_p)]

    # One SHFileOperation deletes the lot: a single permanent-delete warning
    # instead of one per oversized clip.
    keep = ctypes.create_unicode_buffer("\0".join(map(str, paths)) + "\0")
    op = Op()
    op.wFunc = 3                                    # FO_DELETE
    op.pFrom = ctypes.cast(keep, ctypes.c_wchar_p)  # double-NUL terminated
    # UNDO|NOCONFIRM|SILENT|NOERRORUI|NUKEWARNING: a clip too big for the
    # bin would otherwise be deleted for good without asking.
    op.fFlags = 0x0040 | 0x0010 | 0x0004 | 0x0400 | 0x4000
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    # A "No" on the permanent-delete warning still returns zero.
    return result == 0 and not op.aborted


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
    """Root surface: flat dark canvas with optional faint grain."""

    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._grain = None
        self.grain = False

    def set_alpha(self, percent):
        # Opacity is now a flat surface; keep the slot for settings compatibility.
        self.setStyleSheet(
            "QWidget#root { background: #17181c;"
            " border: 1px solid #2b2e35; border-radius: 10px; }")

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
                            9, 9)
        p.setClipPath(path)
        p.drawTiledPixmap(0, 0, self.width(), self.height(), self._grain)
        p.end()


class Header(QWidget):
    """Empty header space drags the frameless window; buttons still click."""

    def __init__(self, window):
        super().__init__()
        self._window = window
        self._grab = None
        self._origin = None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = event.globalPosition().toPoint()
            self._grab = pos - self._window.pos()
            self._origin = pos

    def mouseMoveEvent(self, event):
        filled = getattr(self._window, "_fills_screen", lambda: False)
        if (self._grab is not None and event.buttons() & Qt.LeftButton
                and not self._window.isMaximized() and not filled()):
            pos = event.globalPosition().toPoint()
            if ((pos - self._origin).manhattanLength()
                    < QApplication.startDragDistance()):
                return
            grab = self._grab
            self._grab = None  # native move runs its own loop until release
            handle = self._window.windowHandle()
            if handle is not None and handle.startSystemMove():
                return
            self._grab = grab
            self._window.move(pos - grab)

    def mouseReleaseEvent(self, event):
        self._grab = None
        self._origin = None

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._grab = None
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
    """Close control with a drawn cross, matching the other window buttons."""

    def __init__(self, parent=None, color="#8a93a6", hover="#eef1f6"):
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
        pen = QPen(self._hover if self.underMouse() else self._color, 1.6)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        cx, cy, r = self.width() / 2, self.height() / 2, 4.5
        p.drawLine(QPointF(cx - r, cy - r), QPointF(cx + r, cy + r))
        p.drawLine(QPointF(cx + r, cy - r), QPointF(cx - r, cy + r))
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
        close = CloseDot(self, "#6f7789", "#eef1f6")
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
        self.nav.setFocusPolicy(Qt.StrongFocus)
        self.nav.setAccessibleName("Preferences sections")
        self.nav.setAccessibleDescription(
            "Use the arrow keys to choose a page")
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for name in ("General", "Appearance", "Clips", "Mobile", "Storage",
                     "About"):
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
        foot.setContentsMargins(0, 0, 24, 16)
        foot.addStretch(1)
        hint = QLabel("Changes save automatically")
        hint.setObjectName("rowValue")
        foot.addWidget(hint)
        outer.addLayout(foot)

        for page in (self.general_page(), self.appearance_page(),
                     self.clips_page(), self.mobile_page(),
                     self.storage_page(), self.about_page()):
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
        self.replay.setAccessibleDescription("1 to 15 minutes")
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
        self.bitrate.setAccessibleDescription(
            "20 to 200 megabits per second")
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
        self.mic.setAccessibleDescription(
            "Off, system default or a microphone")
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
        self.opacity.setAccessibleName("Panel opacity")
        self.opacity.setAccessibleDescription("75 to 100 percent")
        value = opacity_percent(self.studio.settings.value("opacity", 95))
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
        self.sort.setAccessibleName("Sort order")
        self.sort.setAccessibleDescription("Newest first or oldest first")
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

    def mobile_page(self):
        page, lay = self.page("Mobile")
        self.section(lay, "Phone")
        self.mobile_status = QLabel()
        self.mobile_status.setObjectName("rowLabel")
        self.mobile_status.setWordWrap(True)
        lay.addWidget(self.mobile_status)
        row = QHBoxLayout()
        pair = QPushButton("Pair phone…")
        pair.setObjectName("mobileBtn")
        pair.setAccessibleName("Pair a phone")
        pair.setCursor(Qt.PointingHandCursor)
        pair.clicked.connect(lambda: self._call("pair_phone"))
        row.addWidget(pair)
        self.mobile_forget = QPushButton("Forget phone")
        self.mobile_forget.setObjectName("mobileBtn")
        self.mobile_forget.setAccessibleName("Forget the paired phone")
        self.mobile_forget.setCursor(Qt.PointingHandCursor)
        self.mobile_forget.clicked.connect(lambda: self._call("forget_phone"))
        row.addWidget(self.mobile_forget)
        row.addStretch(1)
        lay.addLayout(row)

        self.section(lay, "Automatic")
        self.check(lay, "Send new recordings, replays and screenshots "
                        "to my phone", "mobile_auto_export", False)
        note = QLabel("Clips are sent straight to your phone's gallery over "
                      "your home Wi-Fi. Nothing is uploaded to the cloud.")
        note.setObjectName("rowValue")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch(1)
        self.update_mobile()
        return page

    def _call(self, name):
        action = getattr(self.studio, name, None)
        if action is not None:
            action()

    def update_mobile(self):
        raw = self.studio.settings.value("mobile_phone", "")
        phone = mobile.parse_phone(raw if isinstance(raw, str) else "")
        if phone:
            self.mobile_status.setText(
                f"{phone['name'] or 'Phone'} is paired. Clips go to "
                "Movies\\Fragloop and Pictures\\Fragloop on the phone.")
            self.mobile_forget.show()
        else:
            self.mobile_status.setText("No phone paired yet.")
            self.mobile_forget.hide()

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
        btn.setAccessibleName(f"Open {title} folder")
        btn.setToolTip(f"Open {title} folder")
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
        ver = QLabel(f"{APP_VERSION} - By Shaan Katoch")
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
        author = QLabel("Developed by Shaan Katoch")
        author.setObjectName("rowValue")
        lay.addWidget(author)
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

    def closeEvent(self, event):
        if self.bitrate_timer.isActive():
            self.save_bitrate()
        super().closeEvent(event)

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


def explorer_select_args(path):
    """Explorer arguments that open the folder with the file selected.

    Kept as a list so a name with a quote or comma cannot add switches.
    """
    return ["explorer", "/select,", str(path)]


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
        # Keep the None slots: a dropped frame would stretch the rest over
        # its time range and put every later thumbnail out of place.
        images = extract_frames(self.path, times, STRIP_WIDTH)
        try:
            self.ready.emit(images)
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
        self._gen = 0
        self._stop = False
        threading.Thread(target=self._run, daemon=True).start()

    def request(self, seconds):
        with self._wake:
            self._gen += 1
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
                gen = self._gen
            image = extract_frame(self.path, seconds, 760)
            if image is None:
                continue
            with self._wake:
                if self._stop or self._gen != gen:
                    continue  # a newer seek already replaced this one
            try:
                self.frame_ready.emit(seconds, image)
            except RuntimeError:
                return  # the dialog closed


class PreviewCanvas(QWidget):
    """The player image on black, with no editing chrome."""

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
        height = fit_frame_height(self.WIDTH, self.source_width,
                                  self.source_height)
        self._out_size = (self.WIDTH, height)
        with self._lock:
            self._gen += 1
            gen = self._gen
        threading.Thread(target=self._run, args=(seconds, gen),
                         daemon=True).start()

    @staticmethod
    def _reap(proc):
        try:
            proc.kill()
        except OSError:
            pass
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=2)
        except Exception:
            pass

    def stop(self):
        with self._lock:
            self._gen += 1
            proc, self._proc = self._proc, None
        if proc is not None:
            self._reap(proc)

    def _run(self, seconds, gen):
        width, height = self._out_size
        frame_bytes = width * height * 3
        try:
            proc = subprocess.Popen(
                [str(FFMPEG), "-hide_banner", "-loglevel", "error",
                 "-ss", f"{max(0.0, seconds):.3f}",
                 *INPUT_PROTOCOLS, "-i", str(self.path),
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
                self._reap(proc)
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
            self._reap(proc)
            self._finished(gen)

    def _finished(self, gen):
        with self._lock:
            if gen != self._gen:
                return
        try:
            self.finished.emit()
        except RuntimeError:
            pass


class SeekBar(QWidget):
    """A slim scrub slider under the preview, like Filmora's seek bar."""

    seeked = Signal(float)

    def __init__(self, total=0.0, parent=None):
        super().__init__(parent)
        self.total = max(float(total), 0.0)
        self.value = 0.0
        self.start = 0.0
        self.end = self.total
        self._drag = False
        self._hover = False
        self.setFixedHeight(24)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Drag to scrub the preview")
        self.setAccessibleName("Preview position")
        self.setAccessibleDescription("Drag to scrub the preview")

    def set_range(self, start, end):
        self.start = max(0.0, min(float(start), self.total))
        self.end = max(self.start, min(float(end), self.total))
        self.update()

    def set_value(self, seconds):
        self.value = max(0.0, min(float(seconds), self.total))
        self.update()

    def _x(self, seconds):
        left, right = 8.0, max(9.0, self.width() - 8.0)
        if self.total <= 0:
            return left
        return left + seconds / self.total * (right - left)

    def _seconds(self, x):
        left, right = 8.0, max(9.0, self.width() - 8.0)
        if self.total <= 0 or right <= left:
            return 0.0
        return max(0.0, min(self.total,
                            (x - left) / (right - left) * self.total))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        cy = h / 2
        left, right = 8.0, max(9.0, w - 8.0)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#333333"))
        p.drawRoundedRect(QRectF(left, cy - 2, right - left, 4), 2, 2)
        if self.end > self.start:
            p.setBrush(QColor(61, 154, 232, 65))
            p.drawRoundedRect(QRectF(self._x(self.start), cy - 2,
                                     max(2.0, self._x(self.end)
                                         - self._x(self.start)), 4), 2, 2)
        p.setBrush(QColor("#3d9ae8"))
        p.drawRoundedRect(QRectF(left, cy - 1,
                                 max(0.0, self._x(self.value) - left), 2), 1, 1)
        p.setBrush(QColor("#ffffff" if (self._hover or self._drag)
                          else "#e8e8e8"))
        radius = 6.0 if (self._hover or self._drag) else 5.0
        p.drawEllipse(QPointF(self._x(self.value), cy), radius, radius)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or self.total <= 0:
            return
        self._drag = True
        self.set_value(self._seconds(event.position().x()))
        self.seeked.emit(self.value)
        self.update()

    def mouseMoveEvent(self, event):
        if self.total <= 0:
            return
        hover = abs(event.position().x() - self._x(self.value)) <= 12
        if hover != self._hover:
            self._hover = hover
            self.update()
        if self._drag:
            self.set_value(self._seconds(event.position().x()))
            self.seeked.emit(self.value)

    def mouseReleaseEvent(self, event):
        self._drag = False
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)


class TrimTimeline(QWidget):
    """Filmora-style clip track: edge trim, scrub, zoom and split."""

    changed = Signal(float, float)
    seeked = Signal(float)
    edit_started = Signal()
    zoom_changed = Signal(float)
    RULER_TOP = 0
    RULER_H = 26
    TRACK_TOP = 28
    TRACK_GAP = 4
    TRACK_BOTTOM_PAD = 4

    def __init__(self, total, parent=None):
        super().__init__(parent)
        self.total = max(float(total), 0.0)
        self.start = 0.0
        self.end = self.total
        self.playhead = 0.0
        self.frames = []
        self.title = ""
        self._drag = None
        self._hover = None
        self._grab = 0.0
        self._zoom = 0.0
        self._view_start = 0.0
        self.split_at = None
        self.split_base = None
        self.keep_side = None
        self.setMinimumHeight(190)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Drag a clip edge to trim; drag it back out to restore; "
                        "click to scrub; Ctrl+wheel zooms")
        self.setAccessibleName("Trim timeline")
        self.setAccessibleDescription(
            "Drag either edge to trim; click to move the playhead")

    def set_title(self, text):
        self.title = str(text or "")
        self.update()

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
        if self.total <= 0 or not (self.start + 0.05
                                   < seconds < self.end - 0.05):
            return False
        self.split_base = (self.start, self.end)
        self.split_at = float(seconds)
        self.keep_side = "right"
        self.start = self.split_at
        self.end = self.split_base[1]
        self.playhead = self.split_at
        self._ensure_visible(self.playhead)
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
        self._ensure_visible(self.playhead)
        self.changed.emit(self.start, self.end)
        self.seeked.emit(self.playhead)
        self.update()

    def commit_side(self):
        """Drop the dimmed half of a split, keeping the bright one."""
        if self.split_at is None:
            return
        self.drop_split()
        self.changed.emit(self.start, self.end)
        self.seeked.emit(self.playhead)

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
        self._ensure_visible(self.playhead)
        self.update()

    def snapshot(self):
        return (self.start, self.end, self.split_at, self.split_base,
                self.keep_side, self.playhead)

    def restore(self, state):
        (self.start, self.end, self.split_at, self.split_base,
         self.keep_side, self.playhead) = state
        self._ensure_visible(self.playhead)
        self.update()

    def _fit_pps(self):
        if self.total <= 0 or self.width() <= 1:
            return 0.0
        return (self.width() - 1) / self.total

    def _max_pps(self):
        # A short clip already fits above 400 pps; leave it zoom room too.
        return max(400.0, self._fit_pps() * 4.0)

    def pps(self):
        fit = self._fit_pps()
        if fit <= 0:
            return 0.0
        if self._zoom <= 0.0005:
            return fit
        return fit * (self._max_pps() / fit) ** self._zoom

    def view_span(self):
        pps = self.pps()
        if pps <= 0:
            return self.total
        return (self.width() - 1) / pps

    def _clamp_view(self):
        span = self.view_span()
        self._view_start = max(0.0, min(self._view_start,
                                        max(0.0, self.total - span)))

    def _ensure_visible(self, seconds, margin=0.1):
        if self._zoom <= 0.0005 or self.total <= 0 or self.width() <= 1:
            return
        pps = self.pps()
        if pps <= 0:
            return
        w = self.width() - 1
        x = (seconds - self._view_start) * pps
        if margin <= 0:
            # While dragging, scroll only when the edge leaves the view, so
            # the clip does not jump under the cursor.
            if 0 <= x <= w:
                return
            edge = 0.0
        else:
            edge = max(18.0, w * margin)
        if x < edge:
            self._view_start = seconds - edge / pps
        elif x > w - edge:
            self._view_start = seconds - (w - edge) / pps
        self._clamp_view()

    def set_zoom(self, zoom, anchor_x=None):
        zoom = max(0.0, min(float(zoom), 1.0))
        if self.total <= 0 or self.width() <= 1:
            self._zoom = zoom
            self.update()
            return
        if anchor_x is None:
            px = self.x_at(self.playhead)
            anchor_x = px if 0 <= px <= self.width() - 1 else self.width() / 2
        anchor_x = max(0.0, min(float(anchor_x), self.width() - 1))
        anchor = self.time_at(anchor_x)
        self._zoom = zoom
        if zoom <= 0.0005:
            self._view_start = 0.0
        else:
            self._view_start = anchor - anchor_x / self.pps()
            self._clamp_view()
        self.zoom_changed.emit(self._zoom)
        self.update()

    def zoom(self):
        return self._zoom

    def time_at(self, x):
        if self.total <= 0 or self.width() <= 1:
            return 0.0
        pps = self.pps()
        if pps <= 0:
            return 0.0
        return max(0.0, min(self.total, self._view_start + x / pps))

    def x_at(self, seconds):
        if self.total <= 0 or self.width() <= 1:
            return 0.0
        pps = self.pps()
        if pps <= 0:
            return 0.0
        return (seconds - self._view_start) * pps

    def _ticks(self):
        if self.total <= 0 or self.width() <= 1:
            return []
        span = self.view_span()
        target = span / max(1.0, self.width() / 60.0)
        step = 7200.0
        for candidate in (0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120,
                          300, 600, 900, 1800, 3600, 7200):
            if candidate >= target:
                step = float(candidate)
                break
        start = max(0.0, math.floor(self._view_start / step) * step)
        end = min(self.total, self._view_start + span)
        ticks = []
        t = start
        while t <= end + 1e-6:
            ticks.append((t, step))
            t += step
        return ticks

    def _base_range(self):
        """The range the clips occupy: both halves while a split is pending."""
        if self.split_at is not None and self.split_base is not None:
            return self.split_base
        return self.start, self.end

    def track_rects(self):
        """The video and audio lanes, in widget coordinates."""
        top = self.TRACK_TOP
        avail = max(1, self.height() - top - self.TRACK_BOTTOM_PAD)
        gap = self.TRACK_GAP
        video_h = min(96, max(36, round((avail - gap) * 0.66)))
        audio_h = min(34, max(16, avail - video_h - gap))
        video = QRectF(0, top, max(1, self.width()), video_h)
        audio = QRectF(0, video.bottom() + gap, max(1, self.width()), audio_h)
        return video, audio

    def _tooltip_lines(self):
        if self._drag == "start":
            return (f"Start  {format_time(self.start, True)}",
                    f"Length {format_time(self.end - self.start, True)}")
        if self._drag == "end":
            return (f"End    {format_time(self.end, True)}",
                    f"Length {format_time(self.end - self.start, True)}")
        return ()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        font = p.font()
        font.setFamily("Segoe UI")
        font.setPointSizeF(8.5)
        p.setFont(font)
        p.fillRect(self.rect(), QColor("#1c1c1c"))
        if self.total <= 0 or w <= 1:
            return
        pps = self.pps()
        if pps <= 0:
            return

        ruler = QRectF(0, self.RULER_TOP, w, self.RULER_H)
        p.fillRect(ruler, QColor("#181818"))
        p.setPen(QPen(QColor("#2c2c2c"), 1))
        p.drawLine(QPointF(0, ruler.bottom()), QPointF(w, ruler.bottom()))
        p.save()
        p.setClipRect(ruler)
        for t, step in self._ticks():
            x = self.x_at(t)
            p.setPen(QColor("#4a4a4a"))
            p.drawLine(QPointF(x, ruler.bottom() - 8),
                       QPointF(x, ruler.bottom() - 1))
            if x + 60 < w:
                p.setPen(QColor("#8a8a8a"))
                label = (format_ruler(t) if step >= 1
                         else format_time(t, True))
                p.drawText(QRectF(x + 4, ruler.top() + 2, 100, 15),
                           Qt.AlignLeft | Qt.AlignVCenter, label)
            minor = step / 5.0
            if minor * pps >= 7:
                for k in range(1, 5):
                    mx = self.x_at(t + minor * k)
                    p.setPen(QColor("#333333"))
                    p.drawLine(QPointF(mx, ruler.bottom() - 4),
                               QPointF(mx, ruler.bottom() - 1))
        p.restore()

        video, audio = self.track_rects()
        for lane in (video, audio):
            p.setPen(QPen(QColor("#2d2d2d"), 1))
            p.setBrush(QColor("#222222"))
            p.drawRect(lane.adjusted(0.5, 0.5, -0.5, -0.5))

        base_start, base_end = self._base_range()
        x0 = self.x_at(base_start)
        x1 = self.x_at(base_end)
        if x1 - x0 < 1:
            x1 = x0 + 1
        clip_rect = QRectF(x0, video.top(), x1 - x0, video.height())
        clip = QPainterPath()
        clip.addRoundedRect(clip_rect, 2, 2)

        p.save()
        p.setClipPath(clip)
        p.fillRect(clip_rect, QColor("#0d0d0d"))
        if self.frames:
            n = len(self.frames)
            for i, image in enumerate(self.frames):
                if image is None:
                    continue
                t0 = self.total * i / n
                t1 = self.total * (i + 1) / n
                fx0 = self.x_at(t0)
                fx1 = self.x_at(t1)
                if fx1 <= x0 or fx0 >= x1 or fx1 <= fx0:
                    continue
                vx0 = max(x0, fx0)
                vx1 = min(x1, fx1)
                if vx1 - vx0 < 0.5:
                    continue
                sx0 = (vx0 - fx0) / (fx1 - fx0) * image.width()
                sx1 = (vx1 - fx0) / (fx1 - fx0) * image.width()
                p.drawImage(QRectF(vx0, video.top(), vx1 - vx0,
                                   video.height()), image,
                            QRectF(sx0, 0, max(1.0, sx1 - sx0),
                                   image.height()))
        else:
            p.setPen(QColor("#6a6a6a"))
            p.drawText(clip_rect, Qt.AlignCenter, "Loading preview…")
        p.restore()

        audio_rect = QRectF(x0, audio.top() + 2, x1 - x0,
                            max(1.0, audio.height() - 4))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#1d4e80"))
        p.drawRoundedRect(audio_rect, 2, 2)
        p.setPen(QPen(QColor("#3d7db8"), 1))
        p.drawLine(QPointF(audio_rect.left(), audio_rect.top() + 0.5),
                   QPointF(audio_rect.right(), audio_rect.top() + 0.5))
        p.setPen(QPen(QColor("#2d6aa3"), 1))
        p.drawLine(QPointF(audio_rect.left() + 2, audio_rect.center().y()),
                   QPointF(audio_rect.right() - 2, audio_rect.center().y()))

        if self.split_at is not None and self.split_base is not None:
            sx = self.x_at(self.split_at)
            if self.keep_side == "right":
                dim = QRectF(x0, video.top(), sx - x0,
                             audio.bottom() - video.top())
            else:
                dim = QRectF(sx, video.top(), x1 - sx,
                             audio.bottom() - video.top())
            p.fillRect(dim, QColor(8, 8, 8, 165))
            p.setPen(QPen(QColor("#f0f0f0"), 1))
            p.drawLine(QPointF(sx, video.top()), QPointF(sx, audio.bottom()))

        kept_x0 = max(x0, self.x_at(self.start))
        kept_x1 = min(x1, self.x_at(self.end))
        if self.title and kept_x1 - kept_x0 > 40:
            p.save()
            p.setClipRect(QRectF(kept_x0, video.top(), kept_x1 - kept_x0,
                                 video.height()))
            label = p.fontMetrics().elidedText(
                self.title, Qt.ElideMiddle,
                max(10, int(kept_x1 - kept_x0 - 14)))
            box = QRectF(kept_x0 + 4, video.top() + 4,
                         min(p.fontMetrics().horizontalAdvance(label) + 10,
                             kept_x1 - kept_x0 - 8), 17)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 150))
            p.drawRoundedRect(box, 2, 2)
            p.setPen(QColor("#e8e8e8"))
            p.drawText(box.adjusted(5, 0, -4, 0),
                       Qt.AlignLeft | Qt.AlignVCenter, label)
            p.restore()

        for lane in (video, audio):
            p.setPen(QPen(QColor("#3d8bd9"), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(kept_x0, lane.top() + 0.5,
                                     max(1.0, kept_x1 - kept_x0 - 1),
                                     lane.height() - 1), 2, 2)

        for x, side in ((self.x_at(self.start), "start"),
                        (self.x_at(self.end), "end")):
            if x < -8 or x > w + 8:
                continue
            active = side == self._drag or side == self._hover
            p.setPen(QPen(QColor(0, 0, 0, 170), 4 if active else 3))
            p.drawLine(QPointF(x, video.top()), QPointF(x, audio.bottom()))
            p.setPen(QPen(QColor("#ffffff"), 3 if active else 2))
            p.drawLine(QPointF(x, video.top()), QPointF(x, audio.bottom()))
            cy = audio.bottom() - 7
            p.setPen(QPen(QColor("#101010"), 1))
            p.setBrush(QColor("#ffffff"))
            radius = 5.5 if active else 4.5
            p.drawEllipse(QPointF(x, cy), radius, radius)

        if self._drag is None and self._hover in ("start", "end"):
            seconds = self.start if self._hover == "start" else self.end
            hx = self.x_at(seconds)
            text = format_time(seconds, True)
            tw = p.fontMetrics().horizontalAdvance(text) + 12
            bx = hx - tw - 8 if self._hover == "start" else hx + 8
            if bx < 4:
                bx = hx + 8
            elif bx + tw > w - 4:
                bx = hx - tw - 8
            pill = QRectF(min(max(bx, 4), max(4, w - tw - 4)),
                          audio.bottom() - 21, tw, 17)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(25, 25, 25, 230))
            p.drawRoundedRect(pill, 3, 3)
            p.setPen(QColor("#e8e8e8"))
            p.drawText(pill, Qt.AlignCenter, text)

        px = self.x_at(self.playhead)
        if -8 <= px <= w + 8:
            p.setPen(QPen(QColor("#ff5a3c"), 1.5))
            p.drawLine(QPointF(px, self.RULER_H - 10), QPointF(px, h - 2))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#ff5a3c"))
            p.drawPolygon(QPolygonF([QPointF(px - 6, self.RULER_TOP),
                                     QPointF(px + 6, self.RULER_TOP),
                                     QPointF(px, self.RULER_TOP + 11)]))

        if self._drag in ("start", "end"):
            lines = self._tooltip_lines()
            width = max(p.fontMetrics().horizontalAdvance(line)
                        for line in lines) + 22
            height = 42
            edge = self.x_at(self.start if self._drag == "start"
                             else self.end)
            tx = edge + 14 if edge < w / 2 else edge - width - 14
            tx = max(6.0, min(tx, w - width - 6))
            ty = min(video.top() + 8, h - height - 4)
            box = QRectF(tx, ty, width, height)
            p.setPen(QPen(QColor("#3d3d3d"), 1))
            p.setBrush(QColor(37, 37, 37, 242))
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor("#f0f0f0"))
            p.drawText(QRectF(box.left() + 11, box.top() + 4,
                              box.width() - 20, 16),
                       Qt.AlignLeft | Qt.AlignVCenter, lines[0])
            p.setPen(QColor("#9a9a9a"))
            p.drawText(QRectF(box.left() + 11, box.top() + 20,
                              box.width() - 20, 16),
                       Qt.AlignLeft | Qt.AlignVCenter, lines[1])

    def _edge_at(self, x, y):
        if y < self.TRACK_TOP:
            return None
        start_x = self.x_at(self.start)
        end_x = self.x_at(self.end)
        ds = abs(x - start_x)
        de = abs(x - end_x)
        if ds <= 11 and ds <= de and -2 <= start_x <= self.width() + 2:
            return "start"
        if de <= 11 and -2 <= end_x <= self.width() + 2:
            return "end"
        return None

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or self.total <= 0:
            return
        x = event.position().x()
        on_strip = event.position().y() >= self.TRACK_TOP
        if on_strip and self.split_at is not None and self.split_base is not None:
            seconds = self.time_at(x)
            if (self.keep_side == "right"
                    and self.split_base[0] <= seconds < self.split_at):
                self.edit_started.emit()
                self.keep("left")
                return
            if (self.keep_side == "left"
                    and self.split_at < seconds <= self.split_base[1]):
                self.edit_started.emit()
                self.keep("right")
                return
        edge = self._edge_at(x, event.position().y())
        if edge == "start":
            self.edit_started.emit()
            self._drag = "start"
            self._grab = x - self.x_at(self.start)
            self._move_handle(x)
        elif edge == "end":
            self.edit_started.emit()
            self._drag = "end"
            self._grab = x - self.x_at(self.end)
            self._move_handle(x)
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
                self._move_handle(x)
            return
        edge = self._edge_at(x, event.position().y())
        if edge != self._hover:
            self._hover = edge
            self.update()
        self.setCursor(Qt.SizeHorCursor if edge else Qt.PointingHandCursor)

    def mouseReleaseEvent(self, event):
        self._drag = None
        self._grab = 0.0
        self._hover = self._edge_at(event.position().x(),
                                    event.position().y())
        self.setCursor(Qt.SizeHorCursor if self._hover
                       else Qt.PointingHandCursor)
        self.update()

    def leaveEvent(self, event):
        if self._drag is None and self._hover is not None:
            self._hover = None
            self.update()
        super().leaveEvent(event)

    def wheelEvent(self, event):
        if self.total <= 0:
            return
        delta = event.angleDelta().y() or event.angleDelta().x()
        if not delta:
            return
        if event.modifiers() & Qt.ControlModifier:
            self.set_zoom(self._zoom + delta / 1200.0, event.position().x())
            event.accept()
            return
        if self._zoom > 0.0005:
            span = self.view_span()
            self._view_start += delta / 120.0 * span * 0.12
            self._clamp_view()
            self.update()
            event.accept()
            return
        event.ignore()

    def resizeEvent(self, event):
        self._clamp_view()
        self.update()
        super().resizeEvent(event)

    def _move_handle(self, x):
        self.drop_split()
        seconds = self.time_at(x - self._grab)
        if self._drag == "start":
            self.start = min(seconds, max(0.0, self.end - 0.05))
            self.playhead = self.start
        else:
            self.end = max(seconds, min(self.total, self.start + 0.05))
            self.playhead = self.end
        self._ensure_visible(self.playhead, 0.0)
        # Keep the dragged edge under the cursor even if the view scrolled.
        self._grab = x - self.x_at(self.playhead)
        self.changed.emit(self.start, self.end)
        self.seeked.emit(self.playhead)
        self.update()

    def _scrub(self, x):
        self.playhead = self.time_at(x)
        self._ensure_visible(self.playhead, 0.0)
        self.seeked.emit(self.playhead)
        self.update()


class TrimDialog(QDialog):
    """A Filmora-style trim editor: zoom, drag the edges, copy the range."""

    def __init__(self, path, total, parent=None):
        super().__init__(parent)
        self.setObjectName("trimDialog")
        self.setWindowIcon(app_icon())
        self.setWindowModality(Qt.WindowModal)
        self.resize(1100, 820)
        self.setMinimumSize(900, 700)
        self.path = path
        self.total = max(float(total), 0.0)
        self.start_seconds = 0.0
        self.end_seconds = self.total if self.total > 0 else None
        self.segments = []          # ranges queued for their own output
        self.ranges = []            # set on accept; every clip to save
        self._last_tick = 0.0
        self._undo = []
        self._redo = []

        self.setWindowTitle(f"Trim clip - {path.name}")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.preview = PreviewCanvas()
        lay.addWidget(self.preview, 3)

        player = QFrame()
        player.setObjectName("trimPlayer")
        player.setFixedHeight(40)
        player_row = QHBoxLayout(player)
        player_row.setContentsMargins(12, 6, 12, 6)
        player_row.setSpacing(10)
        self.play = QPushButton("▶")
        self.play.setObjectName("playBtn")
        self.play.setFixedSize(28, 26)
        self.play.setCursor(Qt.PointingHandCursor)
        self.play.setToolTip("Play the selected range (Space)")
        self.play.setAccessibleName("Play or pause the selected range")
        self.play.clicked.connect(self.toggle_play)
        player_row.addWidget(self.play)
        self.seek = SeekBar(self.total)
        self.seek.seeked.connect(self._seeked)
        player_row.addWidget(self.seek, 1)
        self.clock = QLabel()
        self.clock.setObjectName("trimClock")
        player_row.addWidget(self.clock)
        lay.addWidget(player)

        bar = QFrame()
        bar.setObjectName("trimBar")
        bar.setFixedHeight(40)
        tools = QHBoxLayout(bar)
        tools.setContentsMargins(10, 6, 10, 6)
        tools.setSpacing(4)
        self.undo = QPushButton("↶")
        self.undo.setObjectName("trimTool")
        self.undo.setFixedSize(28, 28)
        self.undo.setToolTip("Undo (Ctrl+Z)")
        self.undo.setAccessibleName("Undo trim edit")
        self.undo.clicked.connect(self.undo_edit)
        tools.addWidget(self.undo)
        self.redo = QPushButton("↷")
        self.redo.setObjectName("trimTool")
        self.redo.setFixedSize(28, 28)
        self.redo.setToolTip("Redo (Ctrl+Shift+Z)")
        self.redo.setAccessibleName("Redo trim edit")
        self.redo.clicked.connect(self.redo_edit)
        tools.addWidget(self.redo)
        self.delete_btn = QPushButton("🗑")
        self.delete_btn.setObjectName("trimTool")
        self.delete_btn.setFixedSize(28, 28)
        self.delete_btn.setToolTip("Delete the dimmed side (Del)")
        self.delete_btn.setAccessibleName("Delete the dimmed side")
        self.delete_btn.clicked.connect(self._delete_side)
        tools.addWidget(self.delete_btn)
        sep = QFrame()
        sep.setObjectName("trimSep")
        sep.setFixedSize(1, 18)
        tools.addWidget(sep)
        self.split = QPushButton("Split")
        self.split.setObjectName("trimSplit")
        self.split.setFixedHeight(28)
        self.split.setToolTip("Split at the playhead, then click the part to keep")
        self.split.clicked.connect(self.split_here)
        tools.addWidget(self.split)
        self.add = QPushButton("Add clip")
        self.add.setObjectName("trimSplit")
        self.add.setFixedHeight(28)
        self.add.setToolTip("Queue the selected range as another clip (A)")
        self.add.setAccessibleName("Add the selected range as another clip")
        self.add.clicked.connect(self.add_range)
        tools.addWidget(self.add)
        self.clear_batch = QPushButton("Clear")
        self.clear_batch.setObjectName("trimFit")
        self.clear_batch.setFixedHeight(24)
        self.clear_batch.setToolTip("Remove the queued clips")
        self.clear_batch.setAccessibleName("Clear queued clips")
        self.clear_batch.clicked.connect(self.clear_ranges)
        self.clear_batch.hide()
        tools.addWidget(self.clear_batch)
        tools.addStretch(1)
        self.zoom_out = QPushButton("−")
        self.zoom_out.setObjectName("trimTool")
        self.zoom_out.setFixedSize(24, 24)
        self.zoom_out.setToolTip("Zoom out")
        self.zoom_out.setAccessibleName("Zoom out")
        self.zoom_out.clicked.connect(
            lambda: self.zoom.setValue(self.zoom.value() - 80))
        tools.addWidget(self.zoom_out)
        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setObjectName("trimZoom")
        self.zoom.setRange(0, 1000)
        self.zoom.setFixedWidth(120)
        self.zoom.setToolTip("Zoom the timeline for precise cuts (Ctrl+wheel)")
        self.zoom.setAccessibleName("Timeline zoom")
        self.zoom.setAccessibleDescription("Drag to zoom the timeline")
        self.zoom.valueChanged.connect(self._zoom_moved)
        tools.addWidget(self.zoom)
        self.zoom_in = QPushButton("+")
        self.zoom_in.setObjectName("trimTool")
        self.zoom_in.setFixedSize(24, 24)
        self.zoom_in.setToolTip("Zoom in")
        self.zoom_in.setAccessibleName("Zoom in")
        self.zoom_in.clicked.connect(
            lambda: self.zoom.setValue(self.zoom.value() + 80))
        tools.addWidget(self.zoom_in)
        self.fit = QPushButton("Fit")
        self.fit.setObjectName("trimFit")
        self.fit.setFixedHeight(24)
        self.fit.setToolTip("Show the whole clip")
        self.fit.setAccessibleName("Fit the whole clip")
        self.fit.clicked.connect(lambda: self.zoom.setValue(0))
        tools.addWidget(self.fit)
        lay.addWidget(bar)

        self.timeline = TrimTimeline(self.total)
        self.timeline.setEnabled(self.total > 0)
        self.timeline.set_title(path.name)
        self.timeline.changed.connect(self._range_changed)
        self.timeline.seeked.connect(self._seeked)
        self.timeline.edit_started.connect(self._push_history)
        self.timeline.zoom_changed.connect(self._zoom_synced)
        lay.addWidget(self.timeline, 1)

        bottom = QWidget()
        bottom_lay = QVBoxLayout(bottom)
        bottom_lay.setContentsMargins(12, 6, 12, 10)
        bottom_lay.setSpacing(6)
        self.hint = QLabel()
        self.hint.setObjectName("trimHint")
        self.hint.setWordWrap(False)
        bottom_lay.addWidget(self.hint)
        status = QHBoxLayout()
        status.setSpacing(14)
        self.in_pill = QLabel()
        self.in_pill.setObjectName("trimIn")
        self.out_pill = QLabel()
        self.out_pill.setObjectName("trimOut")
        self.selected = QLabel()
        self.selected.setObjectName("trimDur")
        self.batch_label = QLabel()
        self.batch_label.setObjectName("trimDur")
        status.addWidget(self.in_pill)
        status.addWidget(self.out_pill)
        status.addWidget(self.selected)
        status.addWidget(self.batch_label)
        status.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("trimCancel")
        cancel.setFixedHeight(30)
        cancel.clicked.connect(self.reject)
        self.trim = QPushButton("Trim")
        self.trim.setObjectName("trimGo")
        self.trim.setFixedHeight(30)
        self.trim.setDefault(True)
        self.trim.setAccessibleName("Save the selected clips")
        self.trim.clicked.connect(self.accept)
        status.addWidget(cancel)
        status.addWidget(self.trim)
        bottom_lay.addLayout(status)
        lay.addWidget(bottom)

        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)
        for key, slot in (("I", self.set_start_here),
                          ("O", self.set_end_here),
                          ("S", self.split_here),
                          ("A", self.add_range),
                          ("Ctrl+Z", self.undo_edit),
                          ("Ctrl+Shift+Z", self.redo_edit),
                          ("Ctrl+Y", self.redo_edit),
                          ("Delete", self._delete_side),
                          ("Backspace", self._delete_side)):
            QShortcut(QKeySequence(key), self).activated.connect(slot)
        self._space = QShortcut(QKeySequence("Space"), self)
        self._space.activated.connect(self.toggle_play)
        QApplication.instance().focusChanged.connect(self._sync_space)
        self._sync_space(None, QApplication.focusWidget())
        for key, delta in (("Left", -0.1), ("Right", 0.1),
                           ("Shift+Left", -1.0), ("Shift+Right", 1.0)):
            QShortcut(QKeySequence(key), self).activated.connect(
                lambda step=delta: self._nudge(step))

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
        self._update_history()

    def _sync_space(self, old, new):
        # A focused button owns Space; everywhere else it plays the selection.
        self._space.setEnabled(not isinstance(new, QAbstractButton))

    def _range_changed(self, start, end):
        self.in_pill.setText(f"IN  {format_time(start)}")
        self.out_pill.setText(f"OUT {format_time(end)}")
        self.selected.setText(f"LENGTH {end - start:.1f} s")
        self.split.setText("Unsplit" if self.timeline.split_at is not None
                           else "Split")
        self.delete_btn.setEnabled(self.timeline.split_at is not None)
        if self.timeline.split_at is None:
            self.hint.setText(
                "Drag either clip edge to trim, or drag it back out to "
                "restore. Add clip queues the range for another export. "
                "Split at the playhead, then Delete drops the dimmed side. "
                "I / O mark in and out; Ctrl+Z undoes.")
        else:
            kept = "right" if self.timeline.keep_side == "right" else "left"
            other = "left" if kept == "right" else "right"
            self.hint.setText(
                f"The {kept} part is kept; click the dimmed {other} part to "
                "keep that instead, or press Delete to drop it.")
        self.hint.setToolTip(
            "Cuts are re-encoded so they land on the chosen frame. Add clip "
            "queues the current range; Trim saves every queued clip. "
            "Ctrl+wheel zooms the timeline.")
        self.seek.set_range(start, end)
        self._update_clock()
        self._refresh_batch()

    @staticmethod
    def _range_key(start, end):
        return (round(float(start), 3), round(float(end), 3))

    def _current_range(self):
        start, end = self.timeline.start, self.timeline.end
        if end - start < 0.05:
            return None
        return self._range_key(start, end)

    def queued_ranges(self):
        """The queued clips plus the current range, unless it is already queued."""
        ranges = list(self.segments)
        current = self._current_range()
        if current is not None and current not in ranges:
            ranges.append(current)
        return ranges

    def _refresh_batch(self):
        count = len(self.queued_ranges())
        self.batch_label.setText(f"{len(self.segments)} queued"
                                 if self.segments else "")
        self.batch_label.setToolTip("\n".join(
            f"{format_time(start)} – {format_time(end)}"
            for start, end in self.segments))
        self.clear_batch.setVisible(bool(self.segments))
        self.add.setEnabled(self._current_range() is not None)
        self.trim.setText(f"Trim {count} clips" if count > 1 else "Trim")

    def add_range(self):
        current = self._current_range()
        if current is None:
            self._warn("Drag the handles or press I / O to pick a range first.")
            return
        if current not in self.segments:
            self.segments.append(current)
        self._refresh_batch()

    def clear_ranges(self):
        if not self.segments:
            return
        self.segments.clear()
        self._refresh_batch()

    def _zoom_moved(self, value):
        self.timeline.set_zoom(value / 1000.0)

    def _zoom_synced(self, zoom):
        self.zoom.blockSignals(True)
        self.zoom.setValue(round(zoom * 1000))
        self.zoom.blockSignals(False)

    def _push_history(self):
        snap = self.timeline.snapshot()
        if self._undo and self._undo[-1] == snap:
            return
        self._undo.append(snap)
        del self._undo[:-50]
        self._redo.clear()
        self._update_history()

    def _update_history(self):
        self.undo.setEnabled(bool(self._undo))
        self.redo.setEnabled(bool(self._redo))

    def undo_edit(self):
        if not self._undo:
            return
        self._redo.append(self.timeline.snapshot())
        self.timeline.restore(self._undo.pop())
        self._after_restore()

    def redo_edit(self):
        if not self._redo:
            return
        self._undo.append(self.timeline.snapshot())
        self.timeline.restore(self._redo.pop())
        self._after_restore()

    def _after_restore(self):
        self._range_changed(self.timeline.start, self.timeline.end)
        self._seeked(self.timeline.playhead)
        self._update_history()

    def _delete_side(self):
        if self.timeline.split_at is None:
            return
        self._push_history()
        self.timeline.commit_side()

    def _nudge(self, delta):
        self._seeked(max(0.0, min(self.total,
                                  self.timeline.playhead + delta)))

    def split_here(self):
        if self.timeline.split_at is not None:
            self._push_history()
            self.timeline.clear_split()
            return
        at = self.timeline.playhead
        if not (self.timeline.start + 0.05 < at < self.timeline.end - 0.05):
            self._warn("Move the playhead inside the selection first.")
            return
        self._push_history()
        self.timeline.set_split(at)

    def _seeked(self, seconds):
        self._stop_playback()
        if abs(self.timeline.playhead - seconds) > 1e-6:
            self.timeline.set_playhead(seconds)
        self._update_clock()
        self.loader.request(seconds)

    def _stop_playback(self):
        self.timer.stop()
        self.player.stop()
        self.play.setText("▶")

    def set_start_here(self):
        seconds = min(self.timeline.playhead, self.timeline.end)
        if self.timeline.end - seconds < 0.05:
            self._warn("Move the playhead before the out point first.")
            return
        if seconds != self.timeline.start or self.timeline.split_at is not None:
            self._push_history()
        self.timeline.set_range(seconds, self.timeline.end)
        self._range_changed(self.timeline.start, self.timeline.end)
        self._seeked(self.timeline.playhead)

    def set_end_here(self):
        seconds = max(self.timeline.playhead, self.timeline.start)
        if seconds - self.timeline.start < 0.05:
            self._warn("Move the playhead after the in point first.")
            return
        if seconds != self.timeline.end or self.timeline.split_at is not None:
            self._push_history()
        self.timeline.set_range(self.timeline.start, seconds)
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
        self.clock.setText(f"{format_time(self.timeline.playhead, True)} / "
                           f"{format_time(self.timeline.total, True)}")
        self.seek.set_value(self.timeline.playhead)

    def _show_still(self, seconds, image):
        if not self.timer.isActive() and abs(seconds - self.timeline.playhead) <= 0.5:
            self.preview.set_image(image)

    def _show_play_frame(self, seconds, image):
        if self.timer.isActive():
            self.preview.set_image(image)

    def accept(self):
        ranges = self.queued_ranges()
        if self.total <= 0 or not ranges:
            self._warn("Drag the handles or press I / O to pick a range first.")
            return
        self.ranges = ranges
        self.start_seconds, self.end_seconds = (self.timeline.start,
                                                self.timeline.end)
        super().accept()

    def done(self, result):
        self.timer.stop()
        self.loader.stop()
        self.player.stop()
        super().done(result)

    def _warn(self, message):
        QMessageBox(QMessageBox.Warning, "Check the time", message,
                    QMessageBox.Ok, self).exec()


class PairPhoneDialog(QDialog):
    """Find a phone on the Wi-Fi and pair with the code it shows."""

    found = Signal(list)
    paired = Signal(object)
    pair_failed = Signal(str)

    def __init__(self, studio):
        super().__init__(studio)
        self.studio = studio
        self.phone = None
        self._phones = []
        self._busy = False
        self.setObjectName("pairDialog")
        self.setWindowTitle("Pair phone")
        self.setWindowIcon(app_icon())
        self.setWindowModality(Qt.WindowModal)
        self.setFixedSize(460, 430)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(10)

        title = QLabel("Pair your phone")
        title.setObjectName("pageTitle")
        lay.addWidget(title)
        hint = QLabel(
            "Open Fragloop Mobile on your phone and keep it on the same Wi-Fi "
            "as this PC. Pick the phone below, then type the 6-digit code "
            "shown in the app.")
        hint.setObjectName("rowValue")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        row = QHBoxLayout()
        self.status = QLabel("Looking for phones…")
        self.status.setObjectName("rowLabel")
        row.addWidget(self.status)
        row.addStretch(1)
        again = QPushButton("Search again")
        again.setObjectName("setOpen")
        again.setAccessibleName("Search for phones again")
        again.setCursor(Qt.PointingHandCursor)
        again.clicked.connect(self.scan)
        row.addWidget(again)
        lay.addLayout(row)

        self.list = QListWidget()
        self.list.setObjectName("pairList")
        self.list.setFixedHeight(96)
        self.list.currentRowChanged.connect(lambda _row: self._sync())
        lay.addWidget(self.list)

        manual = QHBoxLayout()
        addr_label = QLabel("Phone address")
        addr_label.setObjectName("rowLabel")
        manual.addWidget(addr_label)
        self.address = QLineEdit()
        self.address.setObjectName("pairInput")
        self.address.setPlaceholderText("Optional, e.g. 192.168.1.50")
        self.address.textChanged.connect(lambda _text: self._sync())
        manual.addWidget(self.address, 1)
        lay.addLayout(manual)

        code_row = QHBoxLayout()
        code_label = QLabel("6-digit code")
        code_label.setObjectName("rowLabel")
        code_row.addWidget(code_label)
        self.code = QLineEdit()
        self.code.setObjectName("pairInput")
        self.code.setPlaceholderText("123456")
        self.code.setMaxLength(7)
        self.code.setFixedWidth(120)
        self.code.textChanged.connect(lambda _text: self._sync())
        self.code.returnPressed.connect(self.start_pair)
        code_row.addWidget(self.code)
        code_row.addStretch(1)
        lay.addLayout(code_row)

        self.error = QLabel()
        self.error.setObjectName("pairError")
        self.error.setWordWrap(True)
        lay.addWidget(self.error)
        lay.addStretch(1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("trimCancel")
        cancel.setFixedHeight(32)
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.go = QPushButton("Pair")
        self.go.setObjectName("trimGo")
        self.go.setFixedHeight(32)
        self.go.setCursor(Qt.PointingHandCursor)
        self.go.clicked.connect(self.start_pair)
        buttons.addWidget(self.go)
        lay.addLayout(buttons)

        self.found.connect(self._on_found)
        self.paired.connect(self._on_paired)
        self.pair_failed.connect(self._on_failed)
        self._sync()
        self.scan()

    def scan(self):
        if self._busy:
            return
        self.status.setText("Looking for phones…")
        threading.Thread(target=self._scan_worker, daemon=True).start()

    def _scan_worker(self):
        try:
            phones = mobile.discover(timeout=2.5)
        except Exception:
            phones = []
        try:
            self.found.emit(phones)
        except RuntimeError:
            pass  # the dialog closed while scanning

    def _on_found(self, phones):
        self._phones = phones
        self.list.clear()
        for phone in phones:
            self.list.addItem(f"{phone['name'] or 'Phone'}  ·  "
                              f"{phone['host']}")
        if phones:
            self.list.setCurrentRow(0)
            self.status.setText(
                f"Found {len(phones)} phone"
                f"{'s' if len(phones) != 1 else ''} on this network")
        else:
            self.status.setText("No phone found. Open the phone app on the "
                                "same Wi-Fi, or type its address below.")
        self._sync()

    def _sync(self):
        row = self.list.currentRow()
        has_target = 0 <= row < len(self._phones) or bool(
            self.address.text().strip())
        code = "".join(ch for ch in self.code.text() if ch.isdigit())
        self.go.setEnabled(not self._busy and has_target and len(code) == 6)

    def start_pair(self):
        if self._busy:
            return
        code = "".join(ch for ch in self.code.text() if ch.isdigit())
        if len(code) != 6:
            self.error.setText("Enter the 6-digit code shown in the phone app.")
            return
        row = self.list.currentRow()
        phone = self._phones[row] if 0 <= row < len(self._phones) else None
        address = self.address.text().strip()
        if phone is None and not address:
            self.error.setText("Pick a phone from the list or type its "
                               "address.")
            return
        self._busy = True
        self.error.setText("")
        self.status.setText("Pairing…")
        self._sync()
        threading.Thread(target=self._pair_worker,
                         args=(phone, address, code), daemon=True).start()

    def _pair_worker(self, phone, address, code):
        try:
            if phone is None:
                hosts = mobile.discover(timeout=1.5, hosts=[address])
                if not hosts:
                    raise mobile.MobileError(
                        f"No phone answered at {address}")
                phone = hosts[0]
            result = mobile.pair(phone["host"], phone["port"], code,
                                 socket.gethostname())
        except Exception as e:
            try:
                self.pair_failed.emit(str(e) or "Pairing failed")
            except RuntimeError:
                pass
            return
        try:
            self.paired.emit(result)
        except RuntimeError:
            pass

    def _on_paired(self, phone):
        self.phone = phone
        self.studio.set_mobile_phone(phone)
        self.accept()

    def _on_failed(self, message):
        self._busy = False
        self.status.setText("Not paired")
        self.error.setText(message)
        self._sync()


class TransferProgressDialog(QDialog):
    """Separate window that shows how far a phone transfer has got."""

    def __init__(self, studio, phone_name, count):
        super().__init__(studio)
        self._count = max(1, count)
        self.setObjectName("transferDialog")
        self.setWindowTitle("Sending to phone")
        self.setWindowIcon(app_icon())
        self.setWindowModality(Qt.WindowModal)
        self.setFixedSize(420, 210)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 22)
        lay.setSpacing(8)

        title = QLabel(f"Sending to {phone_name or 'phone'}")
        title.setObjectName("pageTitle")
        lay.addWidget(title)

        self.file = QLabel("Preparing…")
        self.file.setObjectName("transferFile")
        self.file.setWordWrap(True)
        lay.addWidget(self.file)
        lay.addSpacing(4)

        self.percent = QLabel("0%")
        self.percent.setObjectName("transferPercent")
        lay.addWidget(self.percent)

        self.bar = QProgressBar()
        self.bar.setObjectName("transferBar")
        self.bar.setAccessibleName("Transfer progress")
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        lay.addWidget(self.bar)

        self.meta = QLabel("")
        self.meta.setObjectName("transferMeta")
        lay.addWidget(self.meta)
        lay.addStretch(1)

    def update_progress(self, info):
        percent = max(0, min(100, int(info.get("percent", 0))))
        self.bar.setValue(percent)
        self.percent.setText(f"{percent}%")
        self.file.setText(str(info.get("name") or ""))
        parts = []
        count = int(info.get("count", self._count))
        index = int(info.get("index", 1))
        if count > 1:
            parts.append(f"File {index} of {count}")
        total = int(info.get("total", 0))
        if total > 0:
            done = max(0, min(total, int(info.get("done", 0))))
            parts.append(f"{size_text(done)} of {size_text(total)}")
        self.meta.setText("  ·  ".join(parts))


class UpdateDialog(QDialog):
    """Progress for downloading, verifying and installing a new version."""

    cancel_requested = Signal()

    def __init__(self, studio, version):
        super().__init__(studio)
        self.version = version
        self.state = "downloading"
        self.setObjectName("updateDialog")
        self.setWindowTitle("Updating Fragloop")
        self.setWindowIcon(app_icon())
        self.setWindowModality(Qt.WindowModal)
        self.setFixedSize(420, 230)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 22)
        lay.setSpacing(8)

        self.heading = QLabel(f"Downloading Fragloop {version}")
        self.heading.setObjectName("pageTitle")
        lay.addWidget(self.heading)

        self.status = QLabel("Connecting…")
        self.status.setObjectName("updateStatus")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        lay.addSpacing(4)

        self.percent = QLabel("0%")
        self.percent.setObjectName("updatePercent")
        lay.addWidget(self.percent)

        self.bar = QProgressBar()
        self.bar.setObjectName("updateBar")
        self.bar.setAccessibleName("Update progress")
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        lay.addWidget(self.bar)

        self.error = QLabel("")
        self.error.setObjectName("updateError")
        self.error.setWordWrap(True)
        self.error.hide()
        lay.addWidget(self.error)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("updateCancel")
        self.cancel_btn.setCursor(Qt.PointingHandCursor)
        self.cancel_btn.clicked.connect(self._on_button)
        buttons.addWidget(self.cancel_btn)
        lay.addLayout(buttons)
        lay.addStretch(1)

    def update_progress(self, done, total):
        if self.state != "downloading":
            return
        try:
            done = max(0, int(done or 0))
            total = max(0, int(total or 0))
        except (TypeError, ValueError):
            done, total = 0, 0
        percent = max(0, min(100, done * 100 // total)) if total else 0
        self.bar.setValue(percent)
        self.percent.setText(f"{percent}%")
        self.status.setText(f"{size_text(done)} of {size_text(total)}"
                            if total > 0 else f"{size_text(done)} downloaded")

    def set_installing(self):
        self.state = "installing"
        self.heading.setText(f"Installing Fragloop {self.version}")
        self.status.setText("Fragloop will close and restart by itself. "
                            "Your clips and settings stay.")
        self.bar.setValue(100)
        self.percent.setText("100%")
        self.error.hide()
        self.cancel_btn.hide()

    def set_error(self, message):
        self.state = "error"
        self.heading.setText("Update failed")
        self.status.setText("Fragloop was not updated.")
        self.error.setText(str(message or
                               "The update could not be installed."))
        self.error.show()
        self.bar.hide()
        self.percent.hide()
        self.cancel_btn.setText("Close")
        self.cancel_btn.setEnabled(True)
        self.cancel_btn.show()

    def set_cancelling(self):
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.setText("Cancelling…")

    def set_up_to_date(self, version):
        self.state = "message"
        self.setWindowTitle("Fragloop updates")
        self.heading.setText("You're up to date")
        self.status.setText(f"Fragloop {version} is the latest version. "
                            "No updates for now.")
        self.bar.hide()
        self.percent.hide()
        self.error.hide()
        self.cancel_btn.setText("Close")
        self.cancel_btn.setEnabled(True)
        self.cancel_btn.show()

    def set_check_error(self, message):
        self.state = "message"
        self.setWindowTitle("Fragloop updates")
        self.heading.setText("Couldn't check for updates")
        self.status.setText("Check your internet connection and try again.")
        self.error.setText(str(message or "GitHub could not be reached."))
        self.error.show()
        self.bar.hide()
        self.percent.hide()
        self.cancel_btn.setText("Close")
        self.cancel_btn.setEnabled(True)
        self.cancel_btn.show()

    def _on_button(self):
        if self.state == "downloading":
            if self.cancel_btn.isEnabled():
                self.set_cancelling()
                self.cancel_requested.emit()
        elif self.state in ("error", "message"):
            self.accept()

    def closeEvent(self, event):
        if self.state == "downloading":
            if self.cancel_btn.isEnabled():
                self.set_cancelling()
                self.cancel_requested.emit()
            event.ignore()
        elif self.state == "installing":
            event.ignore()
        else:
            super().closeEvent(event)


class ClipRow(QWidget):
    open_failed = Signal(str)

    def __init__(self, path, on_delete, confirm=None, trim_done=None,
                 on_select=None, selected=False, on_send=None):
        super().__init__()
        self.path = path
        self._on_delete = on_delete
        self._confirm = confirm
        self._trim_done = trim_done
        self._on_select = on_select
        self._on_send = on_send
        self.open_failed.connect(self._open_failed)
        self.pending = ".part." in path.name
        self.shot = path.suffix.lower() == ".png"
        stem = path.stem.removesuffix(".part")
        # Saved replays are `_replay.mp4` or `_replay_2.mp4` on a name clash.
        self.buffer = (not self.shot
                       and re.search(r"_replay(?:_\d+)?$", stem) is not None)
        self.setObjectName("shotRow" if self.shot else
                            "bufferRow" if self.buffer else "recordRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(THUMB_H + 58)
        self.setCursor(Qt.ArrowCursor if self.pending
                       else Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus if self.pending else Qt.StrongFocus)

        self._opened_at = 0.0
        self._drag_start = None
        self._hover = 0.0
        self._press = 0.0
        self._lift = 0
        self._image = None
        self._pix = None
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

        # Card: 16:9 thumbnail on top, filename and meta underneath.
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(8, 10, 8, 10)
        self._lay.setSpacing(0)

        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setMinimumWidth(210)
        self._thumb_box = QWidget(self)
        self._thumb_box.setObjectName("clipThumbBox")
        self._thumb_box.setFixedHeight(THUMB_H)
        self._thumb_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._lay.addWidget(self._thumb_box)

        thumb = QLabel(self._thumb_box)
        thumb.setObjectName("clipThumb")
        thumb.setStyleSheet("background: #121316;")
        thumb.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._thumb = thumb

        self.check = Check(self._thumb_box)
        self.check.setFixedSize(18, 18)
        self.check.setChecked(selected and not self.pending)
        self.check.setCursor(Qt.PointingHandCursor)
        self.check.setToolTip("Select for bulk delete")
        self.check.setAccessibleDescription(
            "Adds this item to the Delete selected action")
        self.check.setAccessibleName(
            ("Deselect " if self.check.isChecked() else "Select ") + stem)
        self.check.toggled.connect(self._selection_changed)
        if self.pending:
            self.check.setEnabled(False)
            self.check.setToolTip("Available when the save finishes")

        st = path.stat()
        when = when_text(st.st_mtime)
        size = size_text(st.st_size)
        label = ("Screenshot" if self.shot else
                 "Replay" if self.buffer else "Recording")
        tag = QLabel(label, self._thumb_box)
        tag.setObjectName("shotTag" if self.shot else
                          "bufferTag" if self.buffer else "recordTag")
        tag.setFixedHeight(24)
        tag.setAlignment(Qt.AlignCenter)
        tag.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._tag = tag

        self._len = QLabel("PNG" if self.shot else "--:--", self._thumb_box)
        self._len.setObjectName("clipLen")
        self._len.setFixedHeight(24)
        self._len.setAlignment(Qt.AlignCenter)
        self._len.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        if self.pending:
            self.setToolTip(f"{label}  ·  saving, please wait")
            self.setAccessibleName(f"{label}: {stem}")
            self.setAccessibleDescription(
                "Saving the clip; it will open when ready")
        else:
            self.setToolTip(f"{label}  ·  drag to share  ·  "
                            "double-click to open")
            self.setAccessibleName(f"{label}: {path.name}")
            self.setAccessibleDescription(
                f"{size}  ·  saved {when}  ·  drag to share, "
                "Enter or Space to open, Delete to remove")

        foot = QWidget(self)
        foot.setObjectName("clipFoot")
        foot_lay = QHBoxLayout(foot)
        foot_lay.setContentsMargins(4, 8, 2, 0)
        foot_lay.setSpacing(6)
        text = QVBoxLayout()
        text.setSpacing(2)
        name = QLabel(stem)
        name.setObjectName("clipName")
        # A filename is untrusted text; never let it render as rich text.
        name.setTextFormat(Qt.PlainText)
        name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        name.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        meta = QLabel()
        meta.setObjectName("clipMeta")
        meta.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        meta.setAttribute(Qt.WA_TransparentForMouseEvents, True)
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
        text.addWidget(name)
        text.addWidget(meta)
        foot_lay.addLayout(text, 1)

        remove = QPushButton()
        remove.setObjectName("del")
        remove.setIcon(trash_icon())
        remove.setIconSize(QSize(18, 18))
        remove.setFixedSize(30, 28)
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
        foot_lay.addWidget(remove)
        self._lay.addWidget(foot, 1)
        self._wash.lower()
        self._focus_ring = QFrame(self)
        self._focus_ring.setObjectName("clipFocus")
        self._focus_ring.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._focus_ring.hide()

        if not self.pending:
            loader = thumbnail_loader()
            loader.ready.connect(self._thumb_loaded)
            loader.request(path)
            if not self.shot:
                strip_cache().request(path)

    def _redraw_thumb(self):
        w = max(1, self._thumb_box.width())
        if self._image is None:
            return
        image = self._image.copy(cover_rect(self._image.size(), w,
                                            THUMB_H).toRect())
        pm = QPixmap.fromImage(image.scaled(
            w, THUMB_H, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
        if not pm.isNull():
            self._pix = pm
            self._thumb.setPixmap(rounded(pm))
            self._thumb.setStyleSheet("background: transparent;")

    def _thumb_loaded(self, path, png, seconds):
        if path != str(self.path):
            return
        if png:
            self._image = load_image(Path(png))
            self._redraw_thumb()
        if not self.shot and not self.pending and seconds > 0:
            self._len.setText(clock(seconds))
            self._meta.setText(f"{self._label}  ·  {clock(seconds)}  ·  "
                               f"{self._size}  ·  {self._when}")

    def resizeEvent(self, event):
        self._wash.setGeometry(self.rect())
        self._focus_ring.setGeometry(self.rect())
        w = self._thumb_box.width()
        self._thumb.setGeometry(0, 0, w, THUMB_H)
        self._tag.setGeometry(10, 10, self._tag.sizeHint().width() + 16, 24)
        lw = self._len.sizeHint().width() + 16
        self._len.setGeometry(w - lw - 10, 10, lw, 24)
        self.check.setGeometry(10, THUMB_H - 28, 18, 18)
        self._redraw_thumb()
        super().resizeEvent(event)

    def focusInEvent(self, event):
        if not self.pending:
            self._focus_ring.setGeometry(self.rect())
            self._focus_ring.show()
            self._focus_ring.raise_()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._focus_ring.hide()
        super().focusOutEvent(event)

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
            self._lay.setContentsMargins(8, 10 - lift, 8, 10 + lift)

    def _selection_changed(self, on):
        self.check.setAccessibleName(
            ("Deselect " if on else "Select ") +
            self.path.stem.removesuffix(".part"))
        if self._on_select is not None:
            self._on_select(self.path, on)

    def _delete(self):
        if self.pending:
            return
        if self._confirm and not self._confirm(self.path):
            return
        if recycle(self.path):
            self._on_delete()
        else:
            box = QMessageBox(QMessageBox.Warning, "Could not delete",
                              f"{self.path.name}\n\n"
                              "It may be open in another app. Close it and try "
                              "again.", QMessageBox.Ok, self)
            box.setTextFormat(Qt.PlainText)
            box.exec()

    def context_menu(self):
        menu = QMenu(self)
        play = menu.addAction("Play")
        play.setEnabled(not self.pending)
        play.triggered.connect(self._open)
        trim = menu.addAction("Trim…")
        trim.setEnabled(not self.pending and not self.shot)
        # Let the menu close before the dialog opens.
        trim.triggered.connect(lambda: QTimer.singleShot(0, self._trim))
        send = menu.addAction("Send to phone")
        send.setEnabled(not self.pending)
        send.triggered.connect(self._send)
        reveal = menu.addAction("Open file location")
        reveal.setEnabled(not self.pending)
        reveal.triggered.connect(self._reveal)
        copy = menu.addAction("Copy file path")
        copy.setEnabled(not self.pending)
        copy.triggered.connect(self._copy_path)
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
            subprocess.Popen(explorer_select_args(self.path))
        except Exception as e:
            self.open_failed.emit(str(e))

    def _copy_path(self):
        QApplication.clipboard().setText(str(self.path))

    def _send(self):
        if self.pending or self._on_send is None:
            return
        self._on_send(self.path)

    def _trim(self):
        if self.pending or self.shot or self._trim_done is None:
            return
        # A refresh replaces rows; the modal trim dialog must outlive its row.
        dialog = TrimDialog(self.path, duration(self.path), self.window())
        try:
            accepted = dialog.exec() == QDialog.Accepted
        finally:
            dialog.deleteLater()
        if not accepted:
            return
        ranges = dialog.ranges or [(dialog.start_seconds,
                                    dialog.end_seconds)]
        threading.Thread(target=self._run_trim, args=(ranges,),
                         daemon=True).start()

    def _run_trim(self, ranges):
        try:
            saved = trim_clip_ranges(self.path, ranges)
        except Exception:
            saved = []
        try:
            # Studio owns this signal, so a refresh that replaces this row
            # cannot drop the result.
            self._trim_done.emit(str(self.path), [str(p) for p in saved],
                                 len(ranges))
        except RuntimeError:
            pass  # the window is closing

    def keyPressEvent(self, event):
        if not self.pending:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                self._open()
                event.accept()
                return
            if event.key() == Qt.Key_Delete:
                self._delete()
                event.accept()
                return
        super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._open()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self.pending:
            self._drag_start = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self._drag_start is not None and not self.pending
                and event.buttons() & Qt.LeftButton
                and (event.position().toPoint() - self._drag_start)
                .manhattanLength() >= QApplication.startDragDistance()):
            self._drag_start = None
            self._drag_file()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_start = None
        super().mouseReleaseEvent(event)

    def _share_mime(self):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(self.path))])
        return mime

    def _drag_file(self):
        drag = QDrag(self)
        drag.setMimeData(self._share_mime())
        pm = self._thumb.pixmap()
        if pm is not None and not pm.isNull():
            drag.setPixmap(pm)
            drag.setHotSpot(pm.rect().center())
        drag.exec(Qt.CopyAction)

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
            try:
                self.open_failed.emit(str(e))
            except RuntimeError:
                pass  # the row was replaced while the shell call ran

    def _open_failed(self, message):
        box = QMessageBox(QMessageBox.Warning, "Could not open",
                          f"{self.path.name}\n\n{message}",
                          QMessageBox.Ok)
        box.setTextFormat(Qt.PlainText)
        box.exec()


class Studio(QMainWindow):
    trim_done = Signal(str, list, int)
    mobile_done = Signal(object)
    mobile_progress = Signal(object)
    update_checked = Signal(object)
    update_progress = Signal(object)
    update_finished = Signal(object)
    _last_windowed = None
    _edge_cursor = None
    _resize_grab = None
    _normalizing = False
    _window_ready = False

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Fragloop Studio")
        self.setWindowIcon(app_icon())
        self.setWindowFlags(self.windowFlags() | Qt.FramelessWindowHint
                            | Qt.WindowMinimizeButtonHint
                            | Qt.WindowMaximizeButtonHint
                            | Qt.WindowCloseButtonHint
                            | Qt.WindowSystemMenuHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(760, 520)
        self.trim_done.connect(self.trim_result)
        self.mobile_done.connect(self._mobile_done)
        self.mobile_progress.connect(self._mobile_progress)
        self.update_checked.connect(self._on_update_checked)
        self.update_progress.connect(self._on_update_progress)
        self.update_finished.connect(self._on_update_finished)
        self.transfer_dialog = None
        self._update_release = None
        self._update_busy = False
        self._update_checking = False
        self._update_manual = False
        self._update_cancelled = False
        self._update_dialog = None
        self.settings = QSettings("Fragloop", "Studio")
        self._last_windowed = None
        self._edge_cursor = None
        self._resize_grab = None
        try:
            self.replay_seconds = min(900, max(60, int(
                self.settings.value("replay_seconds", 300))))
        except (TypeError, ValueError):
            self.replay_seconds = 300
        maximized = False
        if (not self.settings.value("remember_geometry", True, bool)
                or not restore_geometry(
                    self, self.settings.value("geometry", QByteArray()))):
            self.setGeometry(self._default_geometry())
        else:
            # Qt's maximize state on a frameless translucent window reports
            # Maximized|FullScreen, covers the taskbar and gets stuck after a
            # minimize and restore. Maximize is a filled work area instead.
            state = self.windowState()
            maximized = (
                bool(state & (Qt.WindowMaximized | Qt.WindowFullScreen))
                or (state == Qt.WindowNoState and self._fills_screen()
                    and self._virtual_area().contains(self.geometry())))
            if state != Qt.WindowNoState:
                normal = self.normalGeometry()
                self.setWindowState(Qt.WindowNoState)
                self.setGeometry(normal if normal.isValid()
                                 else self._default_geometry())
            windowed = self.geometry()
            if maximized:
                saved = self.settings.value("windowed_geometry", QRect())
                if isinstance(saved, QRect) and saved.isValid():
                    windowed = saved
            self._last_windowed = windowed
            if not maximized and self._fills_screen():
                self.setGeometry(self._default_geometry())
        self._fit_on_screen(self._virtual_area())
        if maximized:
            self.setGeometry(self._max_geometry())
        self._remember_windowed()
        self._seen = None
        self._selected = set()
        self._window_styled = False
        self.settings_dialog = None
        self.settings_shortcut = QShortcut(QKeySequence("Ctrl+,"), self)
        self.settings_shortcut.activated.connect(self.open_settings)
        self.refresh_shortcut = QShortcut(QKeySequence("F5"), self)
        self.refresh_shortcut.activated.connect(self.refresh)
        QApplication.instance().installEventFilter(self)

        root = Panel()
        self.root = root
        self.setCentralWidget(root)
        root.setMouseTracking(True)
        self.setMouseTracking(True)
        root.set_alpha(opacity_percent(self.settings.value("opacity", 95)))
        root.set_grain(self.settings.value("grain", False, bool))
        outer = QVBoxLayout(root)
        outer.setContentsMargins(22, 18, 22, 16)
        outer.setSpacing(14)

        header = Header(self)
        head = QHBoxLayout(header)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(11)
        title = QLabel("Fragloop")
        title.setObjectName("title")
        ver_tag = QLabel(APP_VERSION)
        ver_tag.setObjectName("versionTag")
        head.addWidget(Logo(28))
        head.addWidget(title)
        head.addWidget(ver_tag)
        self.tabs = {}
        for name, tip, slot in (
                ("Library", "Clip library", self._tab_library),
                ("Trim", "Trim a video clip", self._tab_trim),
                ("Mobile", "Pair or manage your phone", self._tab_mobile)):
            tab = QPushButton(name)
            tab.setObjectName("tabBtn")
            tab.setCheckable(True)
            tab.setChecked(name == "Library")
            tab.setCursor(Qt.PointingHandCursor)
            tab.setToolTip(tip)
            tab.setAccessibleName(name)
            tab.clicked.connect(slot)
            self.tabs[name] = tab
            head.addWidget(tab)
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
                ("\u2212", "Minimize", self.minimize, "winbtn"),
                ("\u25a1", "Maximize", self.toggle_max, "winbtn"),
                ("", "Close", self.close, "winbtnClose")):
            btn = CloseDot(self) if name == "winbtnClose" else QPushButton(text)
            btn.setObjectName(name)
            btn.setToolTip(tip)
            btn.setAccessibleName(tip)
            btn.setFixedSize(36, 32)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(slot)
            if tip == "Maximize":
                self.max_btn = btn
            head.addWidget(btn)
        self._update_max_button()
        outer.addWidget(header)

        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedHeight(1)
        outer.addWidget(divider)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.count = QLabel()
        self.count.setObjectName("count")
        bar.addWidget(self.count)
        bar.addStretch(1)
        self.select_all = QPushButton("Select all")
        self.select_all.setObjectName("barBtn")
        self.select_all.setCursor(Qt.PointingHandCursor)
        self.select_all.setToolTip("Select every item in the library")
        self.select_all.setAccessibleName("Select all items")
        self.select_all.clicked.connect(self.toggle_select_all)
        bar.addWidget(self.select_all)
        self.bulk_send = QPushButton("Send to phone")
        self.bulk_send.setObjectName("barBtn")
        self.bulk_send.setCursor(Qt.PointingHandCursor)
        self.bulk_send.setToolTip("Send the selected items to your paired phone")
        self.bulk_send.setAccessibleName("Send selected items to phone")
        self.bulk_send.clicked.connect(self.send_selected)
        bar.addWidget(self.bulk_send)
        self.bulk_delete = QPushButton("Delete selected")
        self.bulk_delete.setObjectName("bulkDelete")
        self.bulk_delete.setCursor(Qt.PointingHandCursor)
        self.bulk_delete.setToolTip("Move the selected items to the Recycle Bin")
        self.bulk_delete.setAccessibleName("Delete selected items")
        self.bulk_delete.clicked.connect(self.delete_selected)
        bar.addWidget(self.bulk_delete)
        outer.addLayout(bar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.host = QWidget()
        self.host.setObjectName("clipHost")
        self.list = QGridLayout(self.host)
        self.list.setContentsMargins(0, 0, 6, 0)
        self.list.setHorizontalSpacing(12)
        self.list.setVerticalSpacing(12)
        self._grid_cols = 0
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
        hint = QLabel("Press Alt+P to save a replay, Alt+G to record, "
                      "or Alt+F for a screenshot.")
        hint.setObjectName("emptyHint")
        hint.setAlignment(Qt.AlignCenter)
        el.addWidget(hint, 0, Qt.AlignHCenter)
        el.addStretch(1)
        outer.addWidget(self.empty, 1)

        foot = QHBoxLayout()
        foot.setSpacing(10)
        self.storage_text = QLabel()
        self.storage_text.setObjectName("storageText")
        foot.addWidget(self.storage_text)
        self.storage_bar = QProgressBar()
        self.storage_bar.setObjectName("storageBar")
        self.storage_bar.setTextVisible(False)
        self.storage_bar.setFixedWidth(110)
        self.storage_bar.setToolTip("Clip library size (10 GB reference)")
        foot.addWidget(self.storage_bar)
        self.phone_status = QLabel()
        self.phone_status.setObjectName("phoneStatus")
        foot.addWidget(self.phone_status)
        foot.addStretch(1)
        self.update_btn = QPushButton("Update now")
        self.update_btn.setObjectName("updateBtn")
        self.update_btn.setCursor(Qt.PointingHandCursor)
        self.update_btn.setAccessibleName("Check for updates")
        self.update_btn.setToolTip("Check for updates")
        self.update_btn.clicked.connect(self.start_update)
        foot.addWidget(self.update_btn)
        ver = QLabel(f"v{APP_VERSION} - By Shaan Katoch")
        ver.setObjectName("version")
        foot.addWidget(ver)
        outer.addLayout(foot)

        for folder in (SHOT_DIR, REPLAY_DIR, RECORD_DIR):
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass  # a blocked capture folder must not keep the window shut
        watch = [str(folder) for folder in CAPTURE_DIRS if folder.is_dir()]
        self.watcher = QFileSystemWatcher(watch, self)
        self.watcher.directoryChanged.connect(self.refresh)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        prune_thumb_cache()
        self.refresh()
        self._window_ready = True
        if getattr(sys, "frozen", False):
            QTimer.singleShot(1200, self.check_updates)
            self.update_timer = QTimer(self)
            self.update_timer.timeout.connect(self.check_updates)
            self.update_timer.start(6 * 60 * 60 * 1000)

    def showEvent(self, event):
        super().showEvent(event)
        self._fit_on_screen()
        self._remember_windowed()
        self._update_max_button()
        QTimer.singleShot(0, self._relayout_grid)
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

    def changeEvent(self, event):
        if event.type() == QEvent.WindowStateChange:
            # Win+Up and taskbar Restore can still put the window in Qt's
            # native maximize state; fold it into the filled-work-area mode.
            if (self._window_ready and not self._normalizing
                    and not self.isMinimized()
                    and (self.isMaximized() or self.isFullScreen())):
                self._normalizing = True
                try:
                    self.setWindowState(Qt.WindowNoState)
                    self.setGeometry(self._max_geometry())
                finally:
                    self._normalizing = False
            self._update_max_button()
        super().changeEvent(event)

    def moveEvent(self, event):
        super().moveEvent(event)
        self._fit_live()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_live()
        QTimer.singleShot(0, self._relayout_grid)

    def _screen(self):
        return self.screen() or QGuiApplication.primaryScreen()

    def _fills_screen(self, geo=None):
        geo = self.geometry() if geo is None else geo
        screen = (QGuiApplication.screenAt(geo.center()) or self._screen())
        area = screen.availableGeometry()
        return (geo.contains(area) and geo.width() >= area.width() - 32
                and geo.height() >= area.height() - 32)

    @staticmethod
    def _header_visible(geo, area):
        band = QRect(geo.left(), geo.top(), geo.width(),
                     min(geo.height(), 52))
        visible = band.intersected(area)
        return visible.width() >= 80 and visible.height() >= 16

    def _fit_on_screen(self, area=None):
        # Dragging is free like any window; only rescue a window whose
        # title bar cannot be reached (old saves, unplugged monitors).
        if (self.isMinimized() or self.isMaximized()
                or self.isFullScreen()):
            return
        if area is None:
            screen = (QGuiApplication.screenAt(self.geometry().center())
                      or self._screen())
            area = screen.availableGeometry()
        if self._header_visible(self.geometry(), area):
            return
        width = min(max(self.width(), self.minimumWidth()), area.width())
        height = min(max(self.height(), self.minimumHeight()), area.height())
        x = min(max(self.x(), area.left()), area.right() - width + 1)
        y = min(max(self.y(), area.top()), area.bottom() - height + 1)
        self.setGeometry(x, y, width, height)

    def _virtual_area(self):
        area = None
        for screen in QGuiApplication.screens():
            geo = screen.availableGeometry()
            area = geo if area is None else area.united(geo)
        return area or self._screen().availableGeometry()

    def _remember_windowed(self):
        if (not self.isMinimized() and not self.isMaximized()
                and not self.isFullScreen() and not self._fills_screen()):
            self._last_windowed = self.geometry()

    def _fit_live(self):
        if self._resize_grab is not None or self.isMinimized():
            return
        self._remember_windowed()
        self._update_max_button()

    def _default_geometry(self):
        area = self._screen().availableGeometry()
        width = min(1000, area.width())
        height = min(700, area.height())
        return QRect(area.left() + (area.width() - width) // 2,
                     area.top() + (area.height() - height) // 2,
                     width, height)

    def _restore_target(self):
        area = self._virtual_area()
        target = self._last_windowed
        if (target is not None and target.width() >= self.minimumWidth()
                and target.height() >= self.minimumHeight()
                and target.width() < area.width() - 32
                and target.height() < area.height() - 32
                and self._header_visible(target, area)):
            return target
        return self._default_geometry()

    def _update_max_button(self):
        btn = getattr(self, "max_btn", None)
        if btn is None:
            return
        restore = (self.isMaximized() or self.isFullScreen()
                   or self._fills_screen())
        text = "\u2750" if restore else "\u25a1"
        tip = "Restore" if restore else "Maximize"
        if btn.text() != text:
            btn.setText(text)
        if btn.toolTip() != tip:
            btn.setToolTip(tip)
            btn.setAccessibleName(tip)

    def _edge_at(self, pos):
        if (self.isMinimized() or self.isMaximized()
                or self.isFullScreen() or self._fills_screen()):
            return Qt.Edges()
        edges = Qt.Edges()
        if pos.x() <= RESIZE_MARGIN:
            edges |= Qt.LeftEdge
        if pos.x() >= self.width() - RESIZE_MARGIN:
            edges |= Qt.RightEdge
        if pos.y() <= RESIZE_MARGIN:
            edges |= Qt.TopEdge
        if pos.y() >= self.height() - RESIZE_MARGIN:
            edges |= Qt.BottomEdge
        return edges

    @staticmethod
    def _cursor_for(edges):
        if not edges:
            return None
        left = bool(edges & Qt.LeftEdge)
        right = bool(edges & Qt.RightEdge)
        top = bool(edges & Qt.TopEdge)
        bottom = bool(edges & Qt.BottomEdge)
        if (left and top) or (right and bottom):
            return Qt.SizeFDiagCursor
        if (left and bottom) or (right and top):
            return Qt.SizeBDiagCursor
        if left or right:
            return Qt.SizeHorCursor
        return Qt.SizeVerCursor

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

    def trim_result(self, source, saved, attempted):
        paths = [Path(p) for p in saved]
        if not paths:
            box = QMessageBox(QMessageBox.Warning, "Could not trim",
                              f"Could not trim {Path(source).name}.\n\n"
                              "Is the clip open in a player?",
                              QMessageBox.Ok, self)
            box.setTextFormat(Qt.PlainText)
            box.exec()
            return
        if attempted > len(paths):
            icon = QMessageBox.Warning
            title = "Some clips were not saved"
            text = f"Saved {len(paths)} of {attempted} clips"
        elif len(paths) == 1:
            icon = QMessageBox.Information
            title = "Clip trimmed"
            text = f"Saved {paths[0].name}"
        else:
            icon = QMessageBox.Information
            title = "Clips trimmed"
            text = f"Saved {len(paths)} clips"
        box = QMessageBox(icon, title, text, QMessageBox.Ok, self)
        box.setTextFormat(Qt.PlainText)
        info = "Video and audio were re-encoded for a frame-accurate cut."
        if len(paths) > 1:
            info += "\n\n" + "\n".join(p.name for p in paths[:8])
            if len(paths) > 8:
                info += f"\n… and {len(paths) - 8} more"
        box.setInformativeText(info)
        show = box.addButton("Show in folder", QMessageBox.ActionRole)
        box.exec()
        if box.clickedButton() is show:
            try:
                subprocess.Popen(explorer_select_args(paths[0]))
            except OSError:
                pass
        self.refresh()

    def _row_selected(self, path, on):
        key = str(path)
        if on:
            self._selected.add(key)
        else:
            self._selected.discard(key)
        self._update_selection_ui()

    def toggle_select_all(self):
        rows = []
        for i in range(self.list.count()):
            row = self.list.itemAt(i).widget()
            if isinstance(row, ClipRow) and not row.pending:
                rows.append(row)
        if not rows:
            return
        turn_on = not all(row.check.isChecked() for row in rows)
        for row in rows:
            row.check.setChecked(turn_on)

    def _update_selection_ui(self):
        rows = []
        for i in range(self.list.count()):
            row = self.list.itemAt(i).widget()
            if isinstance(row, ClipRow):
                rows.append(row)
        n = len(self._selected)
        self.bulk_delete.setText(f"Delete selected ({n})")
        self.bulk_delete.setVisible(n > 0)
        self.bulk_send.setText(f"Send to phone ({n})")
        self.bulk_send.setVisible(n > 0)
        live = [row for row in rows if not row.pending]
        self.select_all.setVisible(bool(live))
        self.select_all.setText(
            "Clear selection"
            if live and all(row.check.isChecked() for row in live)
            else "Select all")

    def delete_selected(self):
        paths = sorted(
            (Path(p) for p in self._selected
             if Path(p).exists() and ".part." not in Path(p).name),
            key=str)
        if not paths:
            self._selected.clear()
            self._update_selection_ui()
            self.refresh()
            return
        if not self.confirm_delete(paths):
            return
        if not recycle(paths):
            left = [p for p in paths if p.exists()]
            if left:
                names = "\n".join(p.name for p in left[:8])
                if len(left) > 8:
                    names += f"\n… and {len(left) - 8} more"
                box = QMessageBox(
                    QMessageBox.Warning, "Could not delete",
                    f"{names}\n\nThey may be open in another app. Close them "
                    "and try again.", QMessageBox.Ok, self)
                box.setTextFormat(Qt.PlainText)
                self._selected = {str(p) for p in left}
                box.exec()
                self._update_selection_ui()
                self.refresh()
                return
        self._selected.difference_update(str(p) for p in paths)
        self.refresh()

    def set_mobile_phone(self, phone):
        if phone is None:
            self.settings.setValue("mobile_phone", "")
        else:
            self.settings.setValue("mobile_phone",
                                   json.dumps(phone, separators=(",", ":")))
        self.settings.sync()  # the engine reads the same value live
        if self.settings_dialog is not None:
            self.settings_dialog.update_mobile()

    def forget_phone(self):
        self.set_mobile_phone(None)

    def pair_phone(self):
        dialog = PairPhoneDialog(self)
        try:
            accepted = dialog.exec() == QDialog.Accepted
        finally:
            dialog.deleteLater()
        return accepted and dialog.phone is not None

    def send_selected(self):
        paths = [Path(p) for p in sorted(self._selected)
                 if Path(p).exists() and ".part." not in Path(p).name]
        self.send_to_phone(paths)

    def send_to_phone(self, paths):
        if self.transfer_dialog is not None:
            return  # one manual transfer at a time
        if isinstance(paths, (str, Path)):
            paths = [paths]
        paths = [Path(p) for p in paths
                 if Path(p).exists() and ".part." not in Path(p).name]
        if not paths:
            return
        phone = mobile.load_phone()
        if phone is None:
            if not self.pair_phone():
                return
            phone = mobile.load_phone()
            if phone is None:
                return
        self._open_transfer_dialog(phone, len(paths))
        threading.Thread(target=self._send_worker, args=(phone, paths),
                         daemon=True).start()

    def _open_transfer_dialog(self, phone, count):
        self._close_transfer_progress()
        dialog = TransferProgressDialog(self, phone.get("name") or "phone",
                                        count)
        self.transfer_dialog = dialog
        dialog.show()

    def _mobile_progress(self, info):
        if self.transfer_dialog is not None:
            self.transfer_dialog.update_progress(info)

    def _close_transfer_progress(self):
        dialog = self.transfer_dialog
        self.transfer_dialog = None
        if dialog is not None:
            dialog.close()
            dialog.deleteLater()

    def _send_worker(self, phone, paths):
        sent = 0
        errors = []
        auth = False
        name = phone.get("name") or "phone"
        sizes = []
        for path in paths:
            try:
                sizes.append(max(0, path.stat().st_size))
            except OSError:
                sizes.append(0)
        total_bytes = sum(sizes)
        done_before = 0
        progress_signal = getattr(self, "mobile_progress", None)
        for index, path in enumerate(paths):
            def report(done, _total, base=done_before, index=index,
                       path=path):
                if progress_signal is None:
                    return
                done = max(0, done)
                cap = sizes[index]
                overall = base + (min(done, cap) if cap else done)
                percent = (int(overall * 100 / total_bytes)
                           if total_bytes > 0 else 0)
                try:
                    progress_signal.emit({
                        "percent": percent, "done": overall,
                        "total": total_bytes, "name": path.name,
                        "index": index + 1, "count": len(paths)})
                except RuntimeError:
                    pass  # the window is closing
            try:
                phone = mobile.send(phone, path, progress=report)
                sent += 1
            except mobile.AuthError as e:
                errors.append(f"{path.name}: {e}")
                auth = True
                done_before += sizes[index]
                break
            except mobile.MobileError as e:
                errors.append(f"{path.name}: {e}")
            done_before += sizes[index]
        result = {"sent": sent, "total": len(paths), "errors": errors,
                  "auth": auth, "name": name}
        try:
            # Studio owns this signal, so a refresh cannot drop the result.
            self.mobile_done.emit(result)
        except RuntimeError:
            pass  # the window is closing

    def _mobile_done(self, result):
        self._close_transfer_progress()
        if result["auth"]:
            self.set_mobile_phone(None)
        sent, total = result["sent"], result["total"]
        errors = result["errors"]
        name = result["name"] or "phone"
        if sent == total:
            icon, title = QMessageBox.Information, "Sent to phone"
            text = (f"Sent to {name}." if total == 1
                    else f"Sent {sent} clips to {name}.")
        elif sent:
            icon, title = QMessageBox.Warning, "Some clips were not sent"
            text = f"Sent {sent} of {total} clips to {name}."
        else:
            icon, title = QMessageBox.Warning, "Could not send to phone"
            text = f"Nothing was sent to {name}."
        box = QMessageBox(icon, title, text, QMessageBox.Ok, self)
        box.setTextFormat(Qt.PlainText)
        if errors:
            lines = "\n".join(errors[:6])
            if len(errors) > 6:
                lines += f"\n… and {len(errors) - 6} more"
            box.setInformativeText(lines)
        box.exec()

    def confirm_delete(self, path):
        paths = (list(path) if isinstance(path, (list, tuple, set))
                 else [path])
        if not self.settings.value("confirm_delete", True, bool):
            return True
        box = QMessageBox(self)
        one = len(paths) == 1
        box.setWindowTitle("Delete clip" if one else "Delete clips")
        box.setText(f"Move {paths[0].name} to the Recycle Bin?" if one
                    else f"Move {len(paths)} items to the Recycle Bin?")
        box.setTextFormat(Qt.PlainText)
        if not one:
            names = "\n".join(p.name for p in paths[:8])
            if len(paths) > 8:
                names += f"\n… and {len(paths) - 8} more"
            box.setInformativeText(names)
        box.setIcon(QMessageBox.Question)
        yes = box.addButton("Delete" if one else f"Delete {len(paths)}",
                            QMessageBox.YesRole)
        cancel = box.addButton("Cancel", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is yes

    def _max_geometry(self):
        screen = (QGuiApplication.screenAt(self.geometry().center())
                  or self._screen())
        return screen.availableGeometry()

    def minimize(self):
        if self.isFullScreen():
            self.setWindowState(Qt.WindowNoState)
        self.showMinimized()

    def toggle_max(self):
        if self.isMaximized() or self.isFullScreen():
            self.setWindowState(Qt.WindowNoState)
            self._fit_on_screen()
        elif self._fills_screen():
            self.setGeometry(self._restore_target())
            self._fit_on_screen()
        else:
            self._last_windowed = self.geometry()
            self.setGeometry(self._max_geometry())
        self._update_max_button()

    def _update_edge_cursor(self, global_pos):
        cursor = self._cursor_for(
            self._edge_at(self.mapFromGlobal(global_pos)))
        if cursor == self._edge_cursor:
            return
        self._edge_cursor = cursor
        if cursor is None:
            self.unsetCursor()
        else:
            self.setCursor(cursor)

    def _drag_resize(self, global_pos):
        edges, start_geo, start = self._resize_grab
        delta = global_pos - start
        left, top = start_geo.left(), start_geo.top()
        right, bottom = start_geo.right(), start_geo.bottom()
        if edges & Qt.LeftEdge:
            left = min(left + delta.x(), right - self.minimumWidth() + 1)
        if edges & Qt.RightEdge:
            right = max(right + delta.x(), left + self.minimumWidth() - 1)
        if edges & Qt.TopEdge:
            top = min(top + delta.y(), bottom - self.minimumHeight() + 1)
        if edges & Qt.BottomEdge:
            bottom = max(bottom + delta.y(), top + self.minimumHeight() - 1)
        self.setGeometry(left, top, right - left + 1, bottom - top + 1)
        self._update_max_button()

    def _end_resize(self):
        if self._resize_grab is None:
            return
        self._resize_grab = None
        self.releaseMouse()
        self._remember_windowed()
        self._update_max_button()
        self._update_edge_cursor(QCursor.pos())

    def eventFilter(self, obj, event):
        if isinstance(obj, QWidget) and obj.window() is self:
            kind = event.type()
            if kind == QEvent.MouseMove and self._resize_grab is not None:
                if event.buttons() & Qt.LeftButton:
                    self._drag_resize(event.globalPosition().toPoint())
                else:
                    self._end_resize()
                return True
            if kind == QEvent.MouseMove:
                self._update_edge_cursor(event.globalPosition().toPoint())
            elif kind == QEvent.Enter:
                self._update_edge_cursor(event.globalPosition().toPoint())
            elif kind == QEvent.Leave and self._edge_cursor is not None:
                if self._resize_grab is None:
                    self._edge_cursor = None
                    self.unsetCursor()
            elif (kind == QEvent.MouseButtonPress
                  and event.button() == Qt.LeftButton):
                edges = self._edge_at(self.mapFromGlobal(
                    event.globalPosition().toPoint()))
                if edges:
                    self._resize_grab = (edges, self.geometry(),
                                         event.globalPosition().toPoint())
                    self.grabMouse()
                    self.setCursor(self._cursor_for(edges))
                    return True
            elif (kind == QEvent.MouseButtonRelease
                  and self._resize_grab is not None):
                self._end_resize()
                return True
        return super().eventFilter(obj, event)

    def clips(self):
        found = []
        paths = []
        for folder in CAPTURE_DIRS:
            try:
                paths.extend(folder.iterdir())
            except OSError:
                continue  # the folder was deleted between the check and read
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
                # screenshot parts (gone in a blink). A crashed save's part
                # is hidden after PART_MAX_AGE; delete it too, or it sits
                # in the folder forever.
                if time.time() - mtime > PART_MAX_AGE:
                    try:
                        p.unlink()
                    except OSError:
                        pass
                    continue
                if suffix == ".png":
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
        self._selected.intersection_update(
            str(p) for p in files if ".part." not in p.name)

        while self.list.count():
            item = self.list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        cols = self._grid_columns()
        self._grid_cols = cols
        for idx, path in enumerate(files):
            try:
                row = ClipRow(path, self.refresh, self.confirm_delete,
                              self.trim_done, self._row_selected,
                              str(path) in self._selected,
                              on_send=self.send_to_phone)
            except OSError:
                continue  # deleted between the scan and the row build
            self.list.addWidget(row, idx // cols, idx % cols)

        has = bool(files)
        self.scroll.setVisible(has)
        self.empty.setVisible(not has)
        total = 0
        if has:
            try:
                total = sum(p.stat().st_size for p in files)
            except OSError:
                total = 0
            self.count.setText(f"{len(files)} item{'s' if len(files) != 1 else ''}"
                               f"  ·  {size_text(total)}")
        else:
            self.count.setText("")
        self.storage_text.setText(f"{size_text(total)} in clips")
        self.storage_bar.setValue(min(100, int(total / (10 * 1024**3) * 100)))
        self.phone_status.setText(
            "Phone paired" if self.settings.value("mobile_phone")
            else "Phone not paired")
        self._update_selection_ui()

    def _grid_columns(self):
        width = self.scroll.viewport().width() or (self.width() - 44)
        return max(1, (max(240, width) + 12) // 262)

    def _relayout_grid(self):
        cols = self._grid_columns()
        if cols == self._grid_cols:
            return
        self._grid_cols = cols
        rows = [self.list.itemAt(i).widget() for i in range(self.list.count())]
        for widget in rows:
            self.list.removeWidget(widget)
        for idx, widget in enumerate(rows):
            self.list.addWidget(widget, idx // cols, idx % cols)

    def _tab_library(self):
        self.tabs["Library"].setChecked(True)
        for name, tab in self.tabs.items():
            if name != "Library":
                tab.setChecked(False)

    def _tab_trim(self):
        self._tab_library()
        rows = [self.list.itemAt(i).widget()
                for i in range(self.list.count())
                if isinstance(self.list.itemAt(i).widget(), ClipRow)]
        row = next((r for r in rows if r.check.isChecked() and not r.shot
                    and not r.pending), None)
        if row is None:
            row = next((r for r in rows if not r.shot and not r.pending), None)
        if row is None:
            QMessageBox(QMessageBox.Information, "Trim",
                        "Record a clip or save a replay before trimming.",
                        QMessageBox.Ok, self).exec()
            return
        row._trim()

    def _tab_mobile(self):
        self._tab_library()
        self.pair_phone()

    def check_updates(self):
        """Ask GitHub for a newer desktop build without blocking the window."""
        if self._update_checking or self._update_busy:
            return
        self._update_checking = True
        threading.Thread(target=self._check_update_worker, daemon=True).start()

    def _check_update_worker(self):
        release = None
        error = ""
        try:
            release = updater.check(APP_VERSION)
        except Exception as exc:
            error = str(exc) or "GitHub could not be reached."
        self.update_checked.emit({"release": release, "error": error})

    def _on_update_checked(self, info):
        self._update_checking = False
        info = info if isinstance(info, dict) else {}
        release = info.get("release")
        error = str(info.get("error") or "")
        manual = self._update_manual
        self._update_manual = False
        if self._update_busy:
            return
        self._update_release = release if release else None
        self.update_btn.setEnabled(True)
        self.update_btn.setText("Update now")
        if release:
            version = str(release.get("version") or "")
            self.update_btn.setToolTip(f"Download and install Fragloop {version}")
            self.update_btn.setAccessibleName(f"Update Fragloop to {version}")
        else:
            self.update_btn.setToolTip("Check for updates")
            self.update_btn.setAccessibleName("Check for updates")
        if not manual:
            return
        if release:
            self._begin_update(release)
        else:
            self._show_update_message(error)

    def start_update(self):
        if self._update_busy or self._update_manual:
            return
        release = self._update_release
        if release:
            self._begin_update(release)
            return
        self._update_manual = True
        self.update_btn.setEnabled(False)
        self.update_btn.setText("Checking…")
        if not self._update_checking:
            self.check_updates()

    def _begin_update(self, release):
        self._update_busy = True
        self._update_cancelled = False
        self.update_btn.setEnabled(False)
        self.update_btn.setText("Updating…")
        dialog = UpdateDialog(self, str(release.get("version") or ""))
        dialog.cancel_requested.connect(self.cancel_update)
        dialog.finished.connect(self._dismiss_update_dialog)
        self._update_dialog = dialog
        dialog.show()
        threading.Thread(target=self._update_worker, args=(release,),
                         daemon=True).start()

    def _show_update_message(self, error=""):
        self._dismiss_update_dialog()
        dialog = UpdateDialog(self, APP_VERSION)
        dialog.finished.connect(self._dismiss_update_dialog)
        if error:
            dialog.set_check_error(error)
        else:
            dialog.set_up_to_date(APP_VERSION)
        self._update_dialog = dialog
        dialog.show()

    def cancel_update(self):
        if not self._update_busy or self._update_cancelled:
            return
        self._update_cancelled = True
        if (self._update_dialog is not None
                and self._update_dialog.state == "downloading"):
            self._update_dialog.set_cancelling()

    def _update_worker(self, release):
        try:
            def progress(done, total):
                self.update_progress.emit({"done": done, "total": total})

            installer = updater.download(
                release, updater.updates_dir(), progress=progress,
                cancel=lambda: self._update_cancelled)
            if self._update_cancelled:
                raise updater.UpdateCancelled()
            self.update_progress.emit({"stage": "installing"})
            updater.apply_update(installer)
            self.update_finished.emit({"ok": True, "release": release})
        except updater.UpdateCancelled:
            self.update_finished.emit({"ok": False, "cancelled": True})
        except Exception as exc:
            self.update_finished.emit({"ok": False, "error": str(exc)})

    def _on_update_progress(self, info):
        dialog = self._update_dialog
        if dialog is None or not isinstance(info, dict):
            return
        if info.get("stage") == "installing":
            dialog.set_installing()
        else:
            dialog.update_progress(info.get("done", 0), info.get("total", 0))

    def _on_update_finished(self, result):
        dialog = self._update_dialog
        if result.get("ok"):
            if dialog is not None:
                dialog.set_installing()
            QTimer.singleShot(150, self._close_for_update)
            return
        self._update_busy = False
        self.update_btn.setEnabled(True)
        self.update_btn.setText("Update now")
        if result.get("cancelled"):
            self._update_dialog = None
            if dialog is not None:
                dialog.hide()
                dialog.deleteLater()
            return
        if dialog is not None:
            dialog.set_error(result.get("error") or
                             "The update could not be installed.")

    def _dismiss_update_dialog(self, result=0):
        dialog = self._update_dialog
        self._update_dialog = None
        if dialog is not None:
            dialog.hide()
            dialog.deleteLater()

    def _close_for_update(self):
        dialog = self._update_dialog
        self._update_dialog = None
        if dialog is not None:
            dialog.hide()
            dialog.deleteLater()
        app = QApplication.instance()
        self.close()
        if app is not None:
            app.quit()

    def closeEvent(self, event):
        if hasattr(self, "update_timer"):
            self.update_timer.stop()
        self._update_cancelled = True
        if self.settings_dialog is not None:
            self.settings_dialog.close()
        if self.settings.value("remember_geometry", True, bool):
            if self._fills_screen() and self._last_windowed is not None:
                self.settings.setValue("windowed_geometry",
                                       self._last_windowed)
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
