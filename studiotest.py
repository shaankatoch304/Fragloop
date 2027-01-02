"""Headless checks for the studio clip rows and library filter.

Run: python studiotest.py
"""
import os
import subprocess
import sys
import tempfile
import threading
import time
import wave
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import hashlib
import io

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import (QAbstractAnimation, QEvent, QObject, QPoint,
                            QPointF, QRect, QSettings, Qt, Slot)
from PySide6.QtGui import QImage, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QLabel, QMainWindow, QPushButton,
                               QWidget)

import studio
import updater

app = QApplication([])
app.setStyleSheet(studio.QSS)

# Keep rows fast and independent of the bundled ffmpeg.
_real_thumbnail = studio.thumbnail
studio.thumbnail = lambda path: None
_real_duration = studio.duration
studio.duration = lambda path: 0.0


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def wait_for(predicate, timeout=1.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def make_png(path):
    image = QImage(32, 18, QImage.Format_RGB32)
    image.fill(0x2a3340)
    check(image.save(str(path)), f"could not write {path}")


def row_for(path):
    row = studio.ClipRow(path, lambda: None)
    row.resize(700, studio.THUMB_H + 20)
    row.show()
    app.processEvents()
    return row


def test_types_and_labels(root):
    make_png(root / "shot.png")
    for name in ("clip_replay.mp4", "clip_replay_2.mp4", "clip.mp4",
                 "clip.mkv"):
        (root / name).write_bytes(b"")
    cases = [
        ("shot.png", "shotTag", "Screenshot"),
        ("clip_replay.mp4", "bufferTag", "Replay"),
        ("clip_replay_2.mp4", "bufferTag", "Replay"),
        ("clip.mp4", "recordTag", "Recording"),
        ("clip.mkv", "recordTag", "Recording"),
    ]
    for name, tag_name, label in cases:
        path = root / name
        row = row_for(path)
        tag = row.findChild(QLabel, tag_name)
        check(tag is not None and tag.text() == label,
              f"{name}: tag {tag and tag.text()!r} != {label!r}")
        check(row.toolTip() == f"{label}  ·  drag to share  ·  "
              "double-click to open", f"{name}: tooltip {row.toolTip()!r}")
        check(row.accessibleName() == f"{label}: {name}",
              f"{name}: accessible name {row.accessibleName()!r}")
        check(row.accessibleDescription(), f"{name}: no accessible description")
        check(row.focusPolicy() == Qt.StrongFocus,
              f"{name}: row cannot be reached from the keyboard")
        row.setFocus()
        app.processEvents()
        check(row._focus_ring.isVisible(), f"{name}: no visible focus ring")
        row.clearFocus()
        app.processEvents()
        check(not row._focus_ring.isVisible(), f"{name}: focus ring did not hide")
        row.close()
        row.deleteLater()
    app.processEvents()


def test_drag_shares_file_url(root):
    folder = root / "drag"
    folder.mkdir()
    path = folder / "drag.png"
    make_png(path)
    row = row_for(path)
    mime = row._share_mime()
    urls = mime.urls()
    check(len(urls) == 1, f"drag urls {urls!r}")
    check(Path(urls[0].toLocalFile()) == path,
          f"drag url {urls[0].toLocalFile()!r} != {str(path)!r}")
    check(row.toolTip().startswith("Screenshot  ·  drag to share"),
          f"drag hint missing: {row.toolTip()!r}")
    row.close()
    row.deleteLater()
    app.processEvents()


def test_drag_starts_after_threshold(root):
    folder = root / "dragstart"
    folder.mkdir()
    path = folder / "drag.mp4"
    path.write_bytes(b"x")
    row = row_for(path)
    started = []

    class FakeDrag:
        def __init__(self, parent):
            self.mime = None

        def setMimeData(self, mime):
            self.mime = mime

        def setPixmap(self, pixmap):
            pass

        def setHotSpot(self, pos):
            pass

        def exec(self, action):
            started.append((self.mime, action))
            return action

    original = studio.QDrag
    studio.QDrag = FakeDrag

    def move(pos):
        event = QMouseEvent(QEvent.MouseMove, QPointF(pos),
                            QPointF(row.mapToGlobal(pos)), Qt.NoButton,
                            Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(row, event)

    try:
        start = row.rect().center()
        QTest.mousePress(row, Qt.LeftButton, pos=start)
        move(start + QPoint(2, 2))
        check(not started, "a small movement started a drag")
        move(start + QPoint(QApplication.startDragDistance() + 4, 0))
        check(len(started) == 1, "the drag never started")
        mime, action = started[0]
        check(action == Qt.CopyAction, f"drag action {action!r}")
        check([Path(url.toLocalFile()) for url in mime.urls()] == [path],
              f"dragged {mime.urls()!r}")
        QTest.mouseRelease(row, Qt.LeftButton, pos=start)
    finally:
        studio.QDrag = original
        row.close()
        row.deleteLater()
        app.processEvents()


def test_thumbnail_loading_is_async(root):
    folder = root / "async"
    folder.mkdir()
    path = folder / "async.mp4"
    path.write_bytes(b"x")
    preview = folder / "async_preview.png"
    make_png(preview)
    started = threading.Event()
    release = threading.Event()
    probed = []

    def slow_thumbnail(p):
        started.set()
        release.wait(2)
        return preview

    def slow_duration(p):
        probed.append(p)
        time.sleep(0.2)
        return 10.0

    original = (studio.thumbnail, studio.duration, studio._thumbnail_loader,
                studio.strip_cache)
    studio.thumbnail = slow_thumbnail
    studio.duration = slow_duration
    studio._thumbnail_loader = studio.ThumbnailLoader()  # no earlier jobs
    studio.strip_cache = lambda: SimpleNamespace(request=lambda path: None)
    row = None
    try:
        before = time.monotonic()
        row = row_for(path)
        elapsed = time.monotonic() - before
        check(elapsed < 0.5, f"ClipRow blocked {elapsed:.2f}s on a thumbnail")
        check(not probed, "ClipRow probed the duration on the UI thread")
        thumb = row.findChild(QLabel, "clipThumb")
        check(thumb is not None and thumb.pixmap().isNull(),
              "thumbnail appeared before the worker finished")
        check(started.wait(1), "thumbnail worker never started")
        release.set()
        check(wait_for(lambda: not thumb.pixmap().isNull(), 2),
              "thumbnail never arrived")
    finally:
        release.set()
        (studio.thumbnail, studio.duration, studio._thumbnail_loader,
         studio.strip_cache) = original
        if row is not None:
            row.close()
            row.deleteLater()
            app.processEvents()


def test_animations(root):
    row = row_for(root / "shot.png")
    row._animate_hover(1.0)
    check(wait_for(lambda: row._hover_anim.state() == QAbstractAnimation.Stopped),
          "hover-in did not finish")
    check(row._hover > 0.99, f"hover value {row._hover:.3f}")
    check(abs(row._wash_fx.opacity() - 1.0) < 0.01,
          f"hover opacity {row._wash_fx.opacity():.2f}")
    check(row._lay.contentsMargins().top() == 8,
          f"hover lift {row._lay.contentsMargins().top()}")
    row._animate_hover(1.0)
    check(row._hover_anim.state() == QAbstractAnimation.Stopped,
          "hover restarted while already at target")
    row._pointer_inside = lambda: True
    row.leaveEvent(QEvent(QEvent.Leave))
    check(row._hover_anim.state() == QAbstractAnimation.Stopped,
          "leave inside the row restarted hover-out")
    row._pointer_inside = lambda: False
    row.leaveEvent(QEvent(QEvent.Leave))
    check(row._hover_anim.state() == QAbstractAnimation.Running,
          "leave outside the row did not start hover-out")
    check(wait_for(lambda: row._hover < 0.01), "hover-out did not finish")
    check(abs(row._wash_fx.opacity() - 0.68) < 0.01,
          f"rest opacity {row._wash_fx.opacity():.2f}")
    row._press_anim.start()
    check(wait_for(lambda: row._press > 0.5, 0.6), "press did not peak")
    check(wait_for(lambda: row._press < 0.01, 0.6), "press did not settle")
    row.close()
    row.deleteLater()
    app.processEvents()


def test_open_does_not_block(root):
    path = root / "shot.png"
    row = row_for(path)
    opened = []
    original = studio.os.startfile

    def slow_startfile(target):
        time.sleep(0.4)
        opened.append(target)

    studio.os.startfile = slow_startfile
    try:
        started = time.monotonic()
        QTest.mouseDClick(row, Qt.LeftButton, pos=row.rect().center())
        elapsed = time.monotonic() - started
        check(elapsed < 0.1, f"double-click blocked for {elapsed:.2f}s")
        check(wait_for(lambda: opened == [path], 1.5),
              f"player launch missing: {opened!r}")
    finally:
        studio.os.startfile = original
    row.close()
    row.deleteLater()
    app.processEvents()


def test_failed_open_reports_on_ui_thread(root):
    row = row_for(root / "shot.png")
    seen = []

    class Receiver(QObject):
        @Slot(str)
        def take(self, message):
            seen.append((message, threading.current_thread()))

    receiver = Receiver()
    row.open_failed.disconnect()
    row.open_failed.connect(receiver.take)
    original = studio.os.startfile
    studio.os.startfile = lambda path: (_ for _ in ()).throw(
        OSError("no player"))
    try:
        row._open()
        check(wait_for(lambda: seen), "failure signal never arrived")
    finally:
        studio.os.startfile = original
    message, thread = seen[0]
    check(message == "no player", f"failure message {message!r}")
    check(thread is threading.main_thread(),
          "failure reported off the UI thread")
    row.close()
    row.deleteLater()
    app.processEvents()


def test_delete_failure_is_reported(root):
    folder = root / "delete-failure"
    folder.mkdir()
    path = folder / "busy.mp4"
    path.write_bytes(b"x")
    row = row_for(path)
    seen = {}

    class Box:
        Warning = studio.QMessageBox.Warning
        Ok = studio.QMessageBox.Ok

        def __init__(self, icon, title, text, buttons, parent=None):
            seen["title"] = title
            seen["text"] = text

        def setTextFormat(self, fmt):
            pass

        def exec(self):
            pass

    original_recycle = studio.recycle
    original_box = studio.QMessageBox
    studio.recycle = lambda path: False
    studio.QMessageBox = Box
    try:
        row._delete()
    finally:
        studio.recycle = original_recycle
        studio.QMessageBox = original_box
    check(seen.get("title") == "Could not delete",
          f"delete failure title {seen.get('title')!r}")
    check("busy.mp4" in seen.get("text", ""),
          f"delete failure did not name the clip: {seen.get('text')!r}")
    row.close()
    row.deleteLater()
    app.processEvents()


def test_library_filter(root):
    names = ["shot.png", "clip_replay.mp4", "clip_replay_2.mp4", "clip.mp4",
             "clip.mkv", "old.part.png", "new.part.mp4", "notes.txt"]
    for index, name in enumerate(names):
        path = root / name
        path.write_bytes(b"")
        stamp = 1000 + index
        os.utime(path, (stamp, stamp))

    class Settings:
        def value(self, key, default=None, type=None):
            return True

    original = studio.CAPTURE_DIRS
    studio.CAPTURE_DIRS = (root,)
    try:
        files = studio.Studio.clips(SimpleNamespace(settings=Settings()))
    finally:
        studio.CAPTURE_DIRS = original
    got = [path.name for path in files]
    want = ["clip.mkv", "clip.mp4", "clip_replay_2.mp4", "clip_replay.mp4",
            "shot.png"]
    check(got == want, f"library filter {got!r} != {want!r}")


def test_library_scans_capture_folders(root):
    folders = [root / "Screenshots", root / "Replay Buffer",
               root / "Recordings"]
    names = ["shot_screenshot.png", "clip_replay.mp4", "clip.mp4"]
    for folder, name in zip(folders, names):
        folder.mkdir()
        (folder / name).write_bytes(b"")

    class Settings:
        def value(self, key, default=None, type=None):
            return True

    original = studio.CAPTURE_DIRS
    studio.CAPTURE_DIRS = tuple(folders)
    try:
        files = studio.Studio.clips(SimpleNamespace(settings=Settings()))
    finally:
        studio.CAPTURE_DIRS = original
    check({p.name for p in files} == set(names),
          f"folders not scanned together: {[p.name for p in files]!r}")


def test_library_folder_vanishes(root):
    class Gone:
        def is_dir(self):
            return True

        def iterdir(self):
            raise FileNotFoundError("folder deleted during refresh")

    class Settings:
        def value(self, key, default=None, type=None):
            return default

    original = studio.CAPTURE_DIRS
    studio.CAPTURE_DIRS = (Gone(),)
    try:
        files = studio.Studio.clips(SimpleNamespace(settings=Settings()))
    finally:
        studio.CAPTURE_DIRS = original
    check(files == [], f"a vanished capture folder produced {files!r}")


def test_filename_is_plain_text(root):
    path = root / "a & b.mp4"
    path.write_bytes(b"")
    row = row_for(path)
    name = row.findChild(QLabel, "clipName")
    check(name is not None and name.text() == path.stem,
          f"name label {name and name.text()!r}")
    check(name.textFormat() == Qt.PlainText, "filename rendered as rich text")
    row.close()
    row.deleteLater()
    app.processEvents()


def test_image_caps(root):
    # A tiny file claiming huge dimensions must be rejected before decoding.
    import struct
    import zlib

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))

    bomb = root / "bomb.png"
    bomb.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 100_000, 100_000,
                                     8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\x00"))
        + chunk(b"IEND", b""))
    check(studio.load_image(bomb) is None, "huge image dimensions were loaded")

    tiny = root / "tiny.png"
    make_png(tiny)
    check(studio.load_image(tiny) is not None, "valid image was rejected")
    original = studio.MAX_IMAGE_BYTES
    studio.MAX_IMAGE_BYTES = 8
    try:
        check(studio.load_image(tiny) is None, "oversized file was loaded")
    finally:
        studio.MAX_IMAGE_BYTES = original


def test_corrupt_geometry_is_ignored(root):
    from PySide6.QtCore import QByteArray
    window = QWidget()
    check(not studio.restore_geometry(window, "garbage"),
          "a corrupt saved geometry was restored")
    check(studio.restore_geometry(window, window.saveGeometry()),
          "a valid saved geometry was rejected")
    check(not studio.restore_geometry(window, QByteArray()),
          "an empty saved geometry was accepted")


@contextmanager
def sandboxed_studio(root, name, saved_geometry=None):
    """A real Studio window with temp folders and its own settings file."""
    base = root / name
    base.mkdir()
    saved = {key: getattr(studio, key) for key in (
        "OUT_DIR", "SHOT_DIR", "REPLAY_DIR", "RECORD_DIR", "LEGACY_DIR",
        "CAPTURE_DIRS", "THUMB_DIR", "BUFFER_DIR", "QSettings")}
    out = base / "out"
    shot, replay, record = (out / "Screenshots", out / "Replay Buffer",
                            out / "Recordings")
    legacy = base / "legacy"
    ini = base / "prefs.ini"
    real_settings = saved["QSettings"]
    studio.OUT_DIR = out
    studio.SHOT_DIR, studio.REPLAY_DIR, studio.RECORD_DIR = shot, replay, record
    studio.LEGACY_DIR = legacy
    studio.CAPTURE_DIRS = (shot, replay, record, legacy)
    studio.THUMB_DIR = base / "thumbs"
    studio.BUFFER_DIR = base / "buffer"
    studio.QSettings = lambda *args: real_settings(
        str(ini), real_settings.IniFormat)
    if saved_geometry is not None:
        settings = real_settings(str(ini), real_settings.IniFormat)
        settings.clear()
        settings.setValue("geometry", saved_geometry)
        settings.sync()
    win = None
    try:
        win = studio.Studio()
        yield win
    finally:
        if win is not None:
            win.timer.stop()
            win.close()
            win.deleteLater()
            app.processEvents()
        for key, value in saved.items():
            setattr(studio, key, value)


def send_mouse(widget, kind, local, button, buttons):
    gp = widget.mapToGlobal(local)
    event = QMouseEvent(kind, QPointF(local), QPointF(gp), button, buttons,
                        Qt.NoModifier)
    app.sendEvent(widget, event)
    app.processEvents()


def test_window_maximize_and_minimize(root):
    with sandboxed_studio(root, "win-max") as win:
        area = win.screen().availableGeometry()
        start = QRect(area.left() + 20, area.top() + 30, 760, 520)
        check(start.width() < area.width() - 32
              and start.height() < area.height() - 32,
              f"screen {area} is too small for the window test")
        win.setGeometry(start)
        win.show()
        win._last_windowed = start
        app.processEvents()
        check(win.geometry() == start, f"windowed geometry {win.geometry()}")
        check(win.max_btn.toolTip() == "Maximize", "window started maximized")
        check(win._edge_at(QPoint(2, 2)) == (Qt.LeftEdge | Qt.TopEdge),
              "windowed corner has no resize edges")
        win.toggle_max()
        app.processEvents()
        check(win.geometry() == area,
              f"maximized geometry {win.geometry()} != work area {area}")
        check(not win.isMaximized() and not win.isFullScreen(),
              "maximize used Qt's native fullscreen-like state")
        check(win._fills_screen() and win.max_btn.toolTip() == "Restore",
              "maximized window did not report its restore state")
        check(not win._edge_at(QPoint(2, 2)),
              "maximized corner stays resizable")
        check(not win._edge_at(QPoint(win.width() - 2, win.height() - 2)),
              "maximized corner stays resizable")
        mini = [b for b in win.findChildren(QPushButton)
                if b.accessibleName() == "Minimize"]
        check(len(mini) == 1, "minimize button missing")
        QTest.mouseClick(mini[0], Qt.LeftButton)
        check(wait_for(lambda: win.isMinimized()), "minimize did nothing")
        held = win.geometry()
        win._fit_on_screen(QRect(area.left(), area.top(), 100, 100))
        win._remember_windowed()
        check(win.geometry() == held, "geometry moved while minimized")
        check(not win._edge_at(QPoint(2, 2)), "minimized edge is resizable")
        win.showNormal()
        app.processEvents()
        check(not win.isMinimized(), "window did not restore from minimize")
        check(win.geometry() == area,
              f"restored geometry {win.geometry()} lost the work area")
        QTest.mouseClick(win.max_btn, Qt.LeftButton)
        app.processEvents()
        check(win.geometry() == start,
              f"restore geometry {win.geometry()} != {start}")
        check(win.max_btn.toolTip() == "Maximize", "restore tip not updated")
        check(win._edge_at(QPoint(2, 2)) == (Qt.LeftEdge | Qt.TopEdge),
              "restored window cannot resize from its edges")
        # Win+Up and taskbar menus can still ask Qt to maximize natively.
        win.showMaximized()
        check(wait_for(lambda: win._fills_screen() and not win.isMaximized()
                       and not win.isFullScreen()),
              "native maximize was not folded into the work area")
        check(win.max_btn.toolTip() == "Restore",
              "native maximize did not show Restore")


def test_window_edge_drag_resize(root):
    with sandboxed_studio(root, "win-resize") as win:
        area = win.screen().availableGeometry()
        win.setGeometry(area.left() + 10, area.top() + 10, 780, 580)
        win.show()
        app.processEvents()
        right = QPoint(win.width() - 3, win.height() // 2)
        send_mouse(win.root, QEvent.MouseMove, right, Qt.NoButton,
                   Qt.NoButton)
        check(win.cursor().shape() == Qt.SizeHorCursor,
              f"edge cursor {win.cursor().shape()}")
        send_mouse(win.root, QEvent.MouseButtonPress, right, Qt.LeftButton,
                   Qt.LeftButton)
        check(win._resize_grab is not None,
              "edge press did not start a resize")
        moved = right + QPoint(-15, 0)
        send_mouse(win.root, QEvent.MouseMove, moved, Qt.NoButton,
                   Qt.LeftButton)
        check(win.width() == 765, f"right edge drag width {win.width()}")
        # Free resize: the right edge can pass the work-area border.
        out = moved + QPoint(120, 0)
        send_mouse(win.root, QEvent.MouseMove, out, Qt.NoButton, Qt.LeftButton)
        check(win.width() == 885,
              f"right edge resize clamped at the screen edge: {win.width()}")
        moved = out
        send_mouse(win.root, QEvent.MouseButtonRelease, moved, Qt.LeftButton,
                   Qt.NoButton)
        check(win._resize_grab is None, "resize grab survived the release")
        corner = QPoint(win.width() - 3, win.height() - 3)
        check(win._edge_at(corner) == (Qt.RightEdge | Qt.BottomEdge),
              f"corner edges {win._edge_at(corner)}")
        send_mouse(win.root, QEvent.MouseButtonPress, corner, Qt.LeftButton,
                   Qt.LeftButton)
        moved = corner + QPoint(-15 - 120, -15)
        send_mouse(win.root, QEvent.MouseMove, moved, Qt.NoButton,
                   Qt.LeftButton)
        send_mouse(win.root, QEvent.MouseButtonRelease, moved, Qt.LeftButton,
                   Qt.NoButton)
        check(win.width() == win.minimumWidth(),
              f"corner drag width {win.width()} not clamped")
        check(win.height() == 565, f"corner drag height {win.height()}")
        win.toggle_max()
        app.processEvents()
        right = QPoint(win.width() - 3, win.height() // 2)
        send_mouse(win.root, QEvent.MouseMove, right, Qt.NoButton,
                   Qt.NoButton)
        send_mouse(win.root, QEvent.MouseButtonPress, right, Qt.LeftButton,
                   Qt.LeftButton)
        check(win._resize_grab is None, "maximized window started a resize")
        check(win.geometry() == area, "maximized window moved on edge press")


def test_window_restores_maximized_save(root):
    probe = QMainWindow()
    probe.setWindowFlags(probe.windowFlags() | Qt.FramelessWindowHint)
    probe.setAttribute(Qt.WA_TranslucentBackground, True)
    normal = QRect(30, 40, 760, 520)
    probe.setGeometry(normal)
    probe.show()
    probe.showMaximized()
    app.processEvents()
    check(probe.isMaximized(), "probe did not maximize")
    blob = probe.saveGeometry()
    probe.close()
    probe.deleteLater()
    app.processEvents()
    with sandboxed_studio(root, "win-restore", blob) as win:
        area = win.screen().availableGeometry()
        check(win.windowState() == Qt.WindowNoState,
              f"restored state {win.windowState()}")
        check(not win.isMaximized() and not win.isFullScreen(),
              "restored a native maximize state")
        check(win.geometry() == area,
              f"maximized save opened at {win.geometry()}, not {area}")
        check(win.max_btn.toolTip() == "Restore",
              "maximized save did not show Restore")
        win.show()
        app.processEvents()
        win.toggle_max()
        app.processEvents()
        check(win.geometry() == normal,
              f"restore gave {win.geometry()}, want {normal}")
        check(win.windowState() == Qt.WindowNoState,
              f"restored state {win.windowState()}")


def test_window_restores_custom_maximized_save(root):
    with sandboxed_studio(root, "win-custom-save") as win:
        area = win.screen().availableGeometry()
        start = QRect(area.left() + 20, area.top() + 30, 760, 520)
        check(start.width() < area.width() - 32
              and start.height() < area.height() - 32,
              f"screen {area} is too small for the window test")
        win.setGeometry(start)
        win.show()
        win._last_windowed = start
        app.processEvents()
        win.toggle_max()
        app.processEvents()
        check(win._fills_screen(), "custom maximize did not fill the screen")
        win.close()
        win.settings.sync()
        app.processEvents()
        # On desktop Qt restores the full-work-area geometry exactly; the
        # offscreen plugin shrinks it by frame margins, so pin it back.
        real_restore = studio.restore_geometry

        def restore_filled(window, value):
            ok = real_restore(window, value)
            if ok:
                window.setGeometry(area)
            return ok

        studio.restore_geometry = restore_filled
        try:
            second = studio.Studio()
        finally:
            studio.restore_geometry = real_restore
        try:
            second.show()
            app.processEvents()
            check(second._fills_screen(),
                  "the reopen lost the custom maximized state")
            second.toggle_max()
            app.processEvents()
            check(second.geometry() == start,
                  f"custom maximize restored {second.geometry()}, want {start}")
        finally:
            second.timer.stop()
            second.close()
            second.deleteLater()
            app.processEvents()


def test_window_header_drag_is_free(root):
    with sandboxed_studio(root, "win-drag") as win:
        area = win.screen().availableGeometry()
        start = QRect(area.left() + 20, area.top() + 30, 760, 520)
        win.setGeometry(start)
        win.show()
        app.processEvents()
        header = win.findChild(studio.Header)
        check(header is not None, "window has no drag header")
        spot = QPoint(300, header.height() // 2)
        send_mouse(header, QEvent.MouseButtonPress, spot, Qt.LeftButton,
                   Qt.LeftButton)
        send_mouse(header, QEvent.MouseMove, spot + QPoint(2, 1), Qt.NoButton,
                   Qt.LeftButton)
        check(win.geometry() == start, "a jittery click dragged the window")
        moved = spot + QPoint(60, 40)
        send_mouse(header, QEvent.MouseMove, moved, Qt.NoButton, Qt.LeftButton)
        check(win.pos() == start.topLeft() + QPoint(60, 40),
              f"header drag moved the window to {win.pos()}")
        send_mouse(header, QEvent.MouseButtonRelease, moved, Qt.LeftButton,
                   Qt.NoButton)
        # Free drag like a native window: no clamp at the work-area edge.
        win.setGeometry(start)
        app.processEvents()
        send_mouse(header, QEvent.MouseButtonPress, spot, Qt.LeftButton,
                   Qt.LeftButton)
        far = spot + QPoint(-(start.x() - area.left()) - 120, 0)
        send_mouse(header, QEvent.MouseMove, far, Qt.NoButton, Qt.LeftButton)
        check(win.x() == area.left() - 120,
              f"header drag stopped at the screen edge: x={win.x()}")
        check(not win._fills_screen(),
              "a window hanging off the screen counts as maximized")
        send_mouse(header, QEvent.MouseButtonRelease, far, Qt.LeftButton,
                   Qt.NoButton)
        check(win._last_windowed == win.geometry(),
              "dragged geometry was not remembered")
        # Only a window whose title bar is unreachable gets pulled back.
        win._fit_on_screen(area)
        check(win.x() == area.left() - 120, "_fit_on_screen snapped a free drag")
        hidden = QRect(area.left() - start.width() + 30, start.top(),
                       start.width(), start.height())
        win.setGeometry(hidden)
        app.processEvents()
        win._fit_on_screen(area)
        check(win.geometry() == QRect(area.left(), start.top(), 760, 520),
              f"unreachable title bar was not rescued: {win.geometry()}")
        check(win._header_visible(win.geometry(), area),
              "rescued title bar is still unreachable")
        win.setGeometry(start)
        app.processEvents()
        # Double-click still maximizes and restores, and a filled window
        # does not get dragged off the work area.
        send_mouse(header, QEvent.MouseButtonDblClick, spot, Qt.LeftButton,
                   Qt.LeftButton)
        check(win.geometry() == area,
              f"header double-click did not maximize: {win.geometry()}")
        send_mouse(header, QEvent.MouseButtonPress, spot, Qt.LeftButton,
                   Qt.LeftButton)
        send_mouse(header, QEvent.MouseMove, spot + QPoint(50, 50), Qt.NoButton,
                   Qt.LeftButton)
        send_mouse(header, QEvent.MouseButtonRelease, spot + QPoint(50, 50),
                   Qt.LeftButton, Qt.NoButton)
        check(win.geometry() == area, "maximized window was dragged off")
        send_mouse(header, QEvent.MouseButtonDblClick, spot, Qt.LeftButton,
                   Qt.LeftButton)
        check(win.geometry() == start,
              f"header double-click did not restore: {win.geometry()}")


def test_thumbnail_failure_not_cached(root):
    media = root / "thumb-fail"
    thumbs = root / "thumb-fail-cache"
    media.mkdir()
    clip = media / "broken.mp4"
    clip.write_bytes(b"x")
    calls = []

    def bad_run(args):
        calls.append(args)
        Path(args[-1]).write_bytes(b"partial frame")
        return SimpleNamespace(returncode=1)

    original = (studio.THUMB_DIR, studio.duration, studio._run)
    studio.THUMB_DIR = thumbs
    studio.duration = lambda path: 10.0
    studio._run = bad_run
    try:
        check(_real_thumbnail(clip) is None,
              "a failed frame extraction was reported as a thumbnail")
        check(_real_thumbnail(clip) is None,
              "a failed frame extraction was reused from the cache")
        ours = [a for a in calls if str(clip) in a]
        check(len(ours) == 2,
              f"a failed thumbnail was cached after {len(ours)} run(s)")
        check(not list(thumbs.glob("*.png")),
              "a failed frame left files in the thumbnail cache")
    finally:
        studio.THUMB_DIR, studio.duration, studio._run = original


def test_concat_quoting(root):
    import recorder
    line = recorder._concat_line(Path("C:/x/it's/buf_1.mkv"))
    check(line == "file 'C:/x/it'\\''s/buf_1.mkv'",
          f"concat path not quoted safely: {line!r}")


def test_pending_rows(root):
    part = root / "2026-11-25_12-00-00_replay.part.mp4"
    part.write_bytes(b"x" * 1024)
    os.utime(part, None)

    calls = []
    original_thumb = studio.thumbnail
    studio.thumbnail = lambda path: calls.append(path) or None
    try:
        row = row_for(part)
    finally:
        studio.thumbnail = original_thumb
    check(row.pending, "part row not marked as saving")
    check(row.focusPolicy() == Qt.NoFocus,
          "a saving row can be focused")
    check(not calls, "pending row spent time on a thumbnail")
    meta = row.findChild(QLabel, "clipMeta")
    check(meta is not None and "Saving" in meta.text(),
          f"pending meta {meta and meta.text()!r}")
    remove = row.findChild(QPushButton, "del")
    check(remove is not None and not remove.isEnabled(),
          "delete is enabled while saving")

    opened = []
    original_open = studio.os.startfile
    studio.os.startfile = lambda path: opened.append(path)
    try:
        row._open()
    finally:
        studio.os.startfile = original_open
    check(not opened, "pending clip was opened")

    class Settings:
        def value(self, key, default=None, type=None):
            return True

    original_dir = studio.CAPTURE_DIRS
    studio.CAPTURE_DIRS = (root,)
    try:
        files = studio.Studio.clips(SimpleNamespace(settings=Settings()))
        check(part in files, "fresh part missing from the library")
        stale = root / "stale.part.mp4"
        stale.write_bytes(b"")
        stamp = time.time() - studio.PART_MAX_AGE - 60
        os.utime(stale, (stamp, stamp))
        files = studio.Studio.clips(SimpleNamespace(settings=Settings()))
        check(stale not in files, "stale part shown forever")
        check(not stale.exists(), "stale part kept on disk forever")
    finally:
        studio.CAPTURE_DIRS = original_dir

    row.close()
    row.deleteLater()
    app.processEvents()


def test_pending_finishes(root):
    part = root / "2026-11-26_00-00-00_replay.part.mp4"
    part.write_bytes(b"x")
    os.utime(part, None)
    row = row_for(part)
    check(row.pending, "part row not marked as saving")

    final = root / "2026-11-26_00-00-00_replay.mp4"
    part.rename(final)
    final_row = row_for(final)
    check(not final_row.pending, "finished row still marked as saving")
    check(final_row.buffer, "finished replay lost its type")
    meta = final_row.findChild(QLabel, "clipMeta")
    check(meta is not None and "Saving" not in meta.text(),
          f"finished meta {meta and meta.text()!r}")

    for widget in (row, final_row):
        widget.close()
        widget.deleteLater()
    app.processEvents()


def test_library_sort(root):
    names = ["sort_a.mp4", "sort_b.mp4", "sort_c.mp4"]
    for index, name in enumerate(names):
        path = root / name
        path.write_bytes(b"")
        stamp = 3000 + index
        os.utime(path, (stamp, stamp))

    class Settings:
        def __init__(self, newest):
            self.newest = newest

        def value(self, key, default=None, type=None):
            return self.newest if key == "sort_newest" else default

    original = studio.CAPTURE_DIRS
    studio.CAPTURE_DIRS = (root,)
    try:
        newest = [p.name for p in studio.Studio.clips(
            SimpleNamespace(settings=Settings(True))) if p.name in names]
        oldest = [p.name for p in studio.Studio.clips(
            SimpleNamespace(settings=Settings(False))) if p.name in names]
    finally:
        studio.CAPTURE_DIRS = original
    check(newest == ["sort_c.mp4", "sort_b.mp4", "sort_a.mp4"],
          f"newest order {newest!r}")
    check(oldest == ["sort_a.mp4", "sort_b.mp4", "sort_c.mp4"],
          f"oldest order {oldest!r}")


def test_stale_thumbnail_cache_is_pruned(root):
    media = root / "thumb-media"
    thumbs = root / "thumb-cache"
    media.mkdir()
    thumbs.mkdir()
    live = media / "live.mp4"
    shot = media / "shot.png"
    live.write_bytes(b"x")
    shot.write_bytes(b"x")
    os.utime(live, (123, 123))
    os.utime(shot, (456, 456))
    live_prefix = studio._cache_prefix(live)
    shot_prefix = studio._cache_prefix(shot)
    keep = [thumbs / f"{live_prefix}_v2.png",
            thumbs / f"{live_prefix}_strip.png",
            thumbs / f"{shot_prefix}_shot.png",
            thumbs / "notes.png"]
    for path in keep:
        path.write_bytes(b"x")
    orphan = thumbs / "deleted_789_v2.png"
    orphan.write_bytes(b"x")
    stale = thumbs / f"{live.stem}_122_v2.png"
    stale.write_bytes(b"x")
    original = (studio.THUMB_DIR, studio.CAPTURE_DIRS)
    studio.THUMB_DIR = thumbs
    studio.CAPTURE_DIRS = (media,)
    try:
        studio.prune_thumb_cache()
        check(not orphan.exists(), "thumbnail for a deleted clip was kept")
        check(not stale.exists(), "thumbnail for an older clip version was kept")
        for path in keep:
            check(path.exists(), f"live thumbnail {path.name} was pruned")
    finally:
        studio.THUMB_DIR, studio.CAPTURE_DIRS = original


def test_screenshot_parts_stay_hidden(root):
    shot = root / "hidden.part.png"
    shot.write_bytes(b"")
    os.utime(shot, None)

    class Settings:
        def value(self, key, default=None, type=None):
            return True

    original = studio.CAPTURE_DIRS
    studio.CAPTURE_DIRS = (root,)
    try:
        files = studio.Studio.clips(SimpleNamespace(settings=Settings()))
    finally:
        studio.CAPTURE_DIRS = original
    check(shot not in files, "screenshot part was listed")


def test_pending_context_menu(root):
    part = root / "2026-11-27_01-00-00_replay.part.mp4"
    part.write_bytes(b"x")
    os.utime(part, None)
    row = row_for(part)
    actions = row.context_menu().actions()
    labels = [a.text() for a in actions if not a.isSeparator()]
    check(labels == ["Play", "Trim…", "Send to phone", "Open file location",
                     "Copy file path", "Delete"],
          f"context menu actions {labels!r}")
    check(not any(a.isEnabled() for a in actions if not a.isSeparator()),
          "saving clip offered actions")
    reveal = next((a for a in actions if a.text() == "Open file location"), None)
    check(reveal is not None, "context menu lost Open file location")
    check(not reveal.isEnabled(), "saving clip offered Open file location")
    row.close()
    row.deleteLater()

    final = root / "2026-11-27_01-00-00_replay.mp4"
    final.write_bytes(b"x")
    final_row = row_for(final)
    actions = final_row.context_menu().actions()
    check(all(a.isEnabled() for a in actions if not a.isSeparator()),
          "finished clip disabled a context action")
    reveal = next((a for a in actions if a.text() == "Open file location"), None)
    check(reveal is not None and reveal.isEnabled(),
          "finished clip lost Open file location")
    final_row.close()
    final_row.deleteLater()
    app.processEvents()


def test_keyboard_open(root):
    opened = []
    original = studio.os.startfile
    studio.os.startfile = lambda path: opened.append(path)
    try:
        for key, name in ((Qt.Key_Return, "enter.mp4"),
                          (Qt.Key_Space, "space.mp4")):
            path = root / name
            path.write_bytes(b"x")
            row = row_for(path)
            row.setFocus()
            QTest.keyClick(row, key)
            check(wait_for(lambda: path in opened),
                  f"{key} did not open the clip")
            row.close()
            row.deleteLater()
            app.processEvents()
    finally:
        studio.os.startfile = original


def test_keyboard_delete(root):
    path = root / "keyboard-delete.mp4"
    path.write_bytes(b"x")
    row = row_for(path)
    deleted = []
    original_recycle = studio.recycle
    studio.recycle = lambda path: True
    row._on_delete = lambda: deleted.append(path)
    try:
        row.setFocus()
        QTest.keyClick(row, Qt.Key_Delete)
    finally:
        studio.recycle = original_recycle
    check(deleted == [path], f"Delete removed {deleted!r}")
    row.close()
    row.deleteLater()
    app.processEvents()


def test_row_selection(root):
    folder = root / "selection"
    folder.mkdir()
    path = folder / "pick.mp4"
    path.write_bytes(b"x")
    seen = []
    row = studio.ClipRow(path, lambda: None,
                         on_select=lambda p, on: seen.append((p, on)),
                         selected=True)
    row.resize(700, studio.THUMB_H + 20)
    row.show()
    app.processEvents()
    check(row.check.isChecked(), "a preselected row lost its checkbox")
    check(row.check.accessibleName() == "Deselect pick",
          f"selection name {row.check.accessibleName()!r}")
    row.check.setChecked(False)
    app.processEvents()
    check(seen == [(path, False)], f"deselect callback {seen!r}")
    check(row.check.accessibleName() == "Select pick",
          f"selection name {row.check.accessibleName()!r}")
    row.check.setChecked(True)
    app.processEvents()
    check(seen[-1] == (path, True), f"select callback {seen!r}")
    check(row.check.accessibleName() == "Deselect pick",
          f"selection name {row.check.accessibleName()!r}")
    row.close()
    row.deleteLater()
    app.processEvents()


def test_bulk_delete_selected(root):
    folder = root / "bulk"
    folder.mkdir()
    paths = [folder / "a.mp4", folder / "b.mp4"]
    for path in paths:
        path.write_bytes(b"x")
    calls = []

    class Settings:
        @staticmethod
        def value(key, default=None, type=None):
            return False

    class Fake:
        _selected = {str(path) for path in paths}
        settings = Settings()

        def confirm_delete(self, items):
            calls.append(("confirm", list(items)))
            return True

        def refresh(self):
            calls.append(("refresh",))

    def fake_recycle(items):
        calls.append(("recycle", list(items)))
        return True

    original = studio.recycle
    studio.recycle = fake_recycle
    fake = Fake()
    try:
        studio.Studio.delete_selected(fake)
    finally:
        studio.recycle = original
    check(calls[0] == ("confirm", paths),
          f"bulk confirm asked about {calls[0]!r}")
    check(calls[1] == ("recycle", paths),
          f"bulk recycle got {calls[1]!r}")
    check(calls[-1] == ("refresh",), f"bulk delete did not refresh: {calls!r}")
    check(not fake._selected,
          f"bulk delete left {fake._selected!r} selected")


def test_bulk_delete_reports_partial_failure(root):
    folder = root / "bulk-partial"
    folder.mkdir()
    gone = folder / "gone.mp4"
    busy = folder / "busy.mp4"
    for path in (gone, busy):
        path.write_bytes(b"x")
    seen = {}

    class Box:
        Warning = studio.QMessageBox.Warning
        Ok = studio.QMessageBox.Ok

        def __init__(self, icon, title, text, buttons, parent=None):
            seen["title"] = title
            seen["text"] = text

        def setTextFormat(self, fmt):
            pass

        def exec(self):
            pass

    class Settings:
        @staticmethod
        def value(key, default=None, type=None):
            return False

    class Fake:
        _selected = {str(gone), str(busy)}
        settings = Settings()

        def confirm_delete(self, items):
            return True

        def _update_selection_ui(self):
            pass

        def refresh(self):
            pass

    def fake_recycle(items):
        gone.unlink()
        return False

    original_recycle = studio.recycle
    original_box = studio.QMessageBox
    studio.recycle = fake_recycle
    studio.QMessageBox = Box
    fake = Fake()
    try:
        studio.Studio.delete_selected(fake)
    finally:
        studio.recycle = original_recycle
        studio.QMessageBox = original_box
    check(seen.get("title") == "Could not delete",
          f"partial failure title {seen.get('title')!r}")
    check("busy.mp4" in seen.get("text", ""),
          f"partial failure did not name the busy clip: {seen.get('text')!r}")
    check("gone.mp4" not in seen.get("text", ""),
          f"partial failure named a deleted clip: {seen.get('text')!r}")
    check(fake._selected == {str(busy)},
          f"partial failure kept {fake._selected!r} selected")


def test_bulk_delete_confirmation(root):
    paths = [root / "a.mp4", root / "b.mp4"]
    seen = {"buttons": []}

    class Box:
        Question = studio.QMessageBox.Question
        YesRole = studio.QMessageBox.YesRole
        RejectRole = studio.QMessageBox.RejectRole

        def __init__(self, parent=None):
            pass

        def setWindowTitle(self, text):
            seen["title"] = text

        def setText(self, text):
            seen["text"] = text

        def setTextFormat(self, fmt):
            pass

        def setInformativeText(self, text):
            seen["info"] = text

        def setIcon(self, icon):
            pass

        def addButton(self, text, role):
            seen["buttons"].append(text)
            return text

        def setDefaultButton(self, button):
            seen["default"] = button

        def setEscapeButton(self, button):
            seen["escape"] = button

        def exec(self):
            pass

        def clickedButton(self):
            return seen["buttons"][0]

    class Settings:
        @staticmethod
        def value(key, default=None, type=None):
            return True

    class Fake:
        settings = Settings()

    original = studio.QMessageBox
    studio.QMessageBox = Box
    try:
        accepted = studio.Studio.confirm_delete(Fake(), paths)
    finally:
        studio.QMessageBox = original
    check(accepted, "bulk confirmation did not accept Delete")
    check(seen.get("title") == "Delete clips",
          f"bulk confirmation title {seen.get('title')!r}")
    check(seen.get("text") == "Move 2 items to the Recycle Bin?",
          f"bulk confirmation text {seen.get('text')!r}")
    check("a.mp4" in seen.get("info", "") and "b.mp4" in seen.get("info", ""),
          f"bulk confirmation list {seen.get('info')!r}")
    check(seen.get("default") == "Cancel" and seen.get("escape") == "Cancel",
          "bulk confirmation made Delete the default key")


def test_copy_path(root):
    path = root / "copy me.mp4"
    path.write_bytes(b"x")
    row = row_for(path)
    actions = row.context_menu().actions()
    copy = next((a for a in actions if a.text() == "Copy file path"), None)
    check(copy is not None, "context menu lost Copy file path")
    QApplication.clipboard().clear()
    copy.trigger()
    check(QApplication.clipboard().text() == str(path),
          f"clipboard {QApplication.clipboard().text()!r} != {str(path)!r}")
    row.close()
    row.deleteLater()
    app.processEvents()


def test_quit_waits_for_save(root):
    import recorder
    folder = root / "quit"
    folder.mkdir()
    original = recorder.REPLAY_DIR, recorder.RECORD_DIR
    recorder.REPLAY_DIR = recorder.RECORD_DIR = folder
    part = folder / "clip.part.mp4"
    part.write_bytes(b"x")
    started = threading.Event()

    def hold_save():
        with recorder._save_lock:
            started.set()
            time.sleep(0.3)

    thread = threading.Thread(target=hold_save)
    thread.start()
    check(started.wait(1), "save thread did not start")
    try:
        before = time.monotonic()
        recorder._wait_for_save()
        elapsed = time.monotonic() - before
        check(elapsed >= 0.2, f"quit did not wait for the save ({elapsed:.2f}s)")
        check(not part.exists(), "quit left a .part.mp4 behind")
    finally:
        thread.join(2)
        recorder.REPLAY_DIR, recorder.RECORD_DIR = original


def test_quit_keeps_active_trim(root):
    import recorder
    folder = root / "quit-trim"
    folder.mkdir()
    original = recorder.REPLAY_DIR, recorder.RECORD_DIR
    recorder.REPLAY_DIR = recorder.RECORD_DIR = folder
    trim = folder / "clip_trim.part.mp4"
    trim.write_bytes(b"x")
    replay = folder / "2026-12-13_12-00-00_replay.part.mp4"
    replay.write_bytes(b"x")
    recording = folder / "2026-12-13_12-00-00.part.mp4"
    recording.write_bytes(b"x")
    try:
        recorder._wait_for_save()
    finally:
        recorder.REPLAY_DIR, recorder.RECORD_DIR = original
    check(trim.exists(), "quitting deleted a trim that was still encoding")
    check(not replay.exists() and not recording.exists(),
          "quit left an engine .part.mp4 behind")


def test_shutdown_not_vetoed(root):
    import ctypes
    import pystray
    import recorder

    icon = pystray.Icon("shutdowntest", recorder._icon_image("gray"),
                        "shutdowntest")
    recorder._install_shutdown_handlers(icon)
    calls = []
    done = threading.Event()
    original_quit = recorder._quit

    def fake_quit(icon=None, item=None):
        calls.append(True)
        done.set()

    recorder._quit = fake_quit
    user32 = ctypes.windll.user32
    user32.SendMessageTimeoutW.argtypes = [
        ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t,
        ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_ssize_t)]
    user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t

    def send(msg, wparam):
        result = ctypes.c_ssize_t(0)
        ok = user32.SendMessageTimeoutW(
            icon._hwnd, msg, wparam, 0, 0x0002, 3000, ctypes.byref(result))
        return ok, result.value

    try:
        icon.run_detached()
        deadline = time.monotonic() + 5
        while (not (icon._hwnd and icon._running)
               and time.monotonic() < deadline):
            time.sleep(0.01)
        check(bool(icon._hwnd), "tray window did not start")
        ok, result = send(0x0011, 0)  # WM_QUERYENDSESSION
        check(ok and result == 1,
              f"WM_QUERYENDSESSION vetoed shutdown ({ok}, {result})")
        ok, _ = send(0x0016, 0)  # WM_ENDSESSION with wParam FALSE (cancelled)
        check(ok, "cancelled WM_ENDSESSION did not return")
        check(not calls, "cancelled session end stopped the engine")
        ok, _ = send(0x0016, 1)  # WM_ENDSESSION with wParam TRUE
        check(ok, "WM_ENDSESSION did not return")
        check(done.wait(2), "WM_ENDSESSION did not stop the engine")
    finally:
        recorder._quit = original_quit
        icon.stop()
        thread = getattr(icon, "_thread", None)
        if thread is not None:
            thread.join(2)


def test_open_log(root):
    import recorder
    original_log = recorder.LOG
    original_start = recorder.os.startfile
    log = root / "nested" / "recorder.log"
    opened = []
    recorder.LOG = log
    recorder.os.startfile = lambda path: opened.append(path)
    try:
        recorder._open_log()
        check(opened == [log], f"log not opened: {opened!r}")
        check(log.exists(), "log file was not created")
    finally:
        recorder.LOG = original_log
        recorder.os.startfile = original_start


def test_folder_menu_action(root):
    import recorder
    opened = []
    original = recorder.os.startfile
    recorder.os.startfile = lambda path: opened.append(path)
    try:
        recorder._open_folder(None, None)
    finally:
        recorder.os.startfile = original
    check(opened == [str(recorder.OUT_DIR)],
          f"folder menu action opened {opened!r}")


def test_prune_cleans_stale_temp_files(root):
    import recorder
    original_dir = recorder.BUFFER_DIR
    original_disk = recorder.shutil.disk_usage
    original_keep = recorder._keep_segments
    original_audio = recorder.KEEP_AUDIO_FILES
    recorder.BUFFER_DIR = root
    recorder.shutil.disk_usage = lambda path: SimpleNamespace(free=100 * 2**30)
    recorder._keep_segments = lambda: 2
    recorder.KEEP_AUDIO_FILES = 2
    try:
        for name in ("tail_1.wav", "save_x.mkv", "list_x.txt",
                     "2026-11-27_01-00-00.video.mkv",
                     "buf_1.mkv", "buf_2.mkv", "buf_3.mkv",
                     "aud_1.pcm", "aud_2.pcm", "aud_3.pcm"):
            path = root / name
            path.write_bytes(b"x")
            stamp = time.time() - recorder.TEMP_MAX_AGE - 60
            os.utime(path, (stamp, stamp))
        fresh = root / "tail_fresh.wav"
        fresh.write_bytes(b"x")
        recorder._prune_buffer()
        check(fresh.exists(), "active tail was pruned")
        for name in ("tail_1.wav", "save_x.mkv", "list_x.txt",
                     "2026-11-27_01-00-00.video.mkv",
                     "buf_1.mkv", "aud_1.pcm"):
            check(not (root / name).exists(), f"stale temp {name} kept")
        for name in ("buf_3.mkv", "aud_3.pcm"):
            check((root / name).exists(), f"newest buffer file {name} pruned")
    finally:
        recorder.BUFFER_DIR = original_dir
        recorder.shutil.disk_usage = original_disk
        recorder._keep_segments = original_keep
        recorder.KEEP_AUDIO_FILES = original_audio


def test_manual_audio_anchor(root):
    import recorder
    path = root / "manual.mkv"
    path.write_bytes(b"x")
    started = 1000.0
    check(recorder._manual_end_time(path, 60.0, started)
          == started + 60.0 + recorder.MANUAL_START_LAG,
          "manual audio anchored to the file close instead of the start")
    stamp = 2000.0
    os.utime(path, (stamp, stamp))
    check(abs(recorder._manual_end_time(path, 60.0, 0.0)
              - (stamp + recorder.MANUAL_START_LAG)) < 0.01,
          "manual audio fallback lost the mtime anchor")


def test_direct_mux_trims_startup_audio(root):
    import recorder
    realtek = "Speakers (Realtek(R) Audio) [Loopback]"
    jbl = "Headphones (JBL Tune 720BT) [Loopback]"
    skip = recorder._manual_audio_skip(1000.0, 999.0, realtek)
    check(abs(skip - (1.0 + recorder.MANUAL_START_LAG
                      + recorder.MANUAL_LOOPBACK_LAG_BY_DEVICE["Realtek"]))
          < 0.001, f"Realtek direct skip was {skip}")
    skip = recorder._manual_audio_skip(1000.0, 999.0, jbl)
    check(abs(skip - (1.0 + recorder.MANUAL_START_LAG)) < 0.001,
          f"JBL direct skip changed: {skip}")
    check(recorder._manual_audio_skip(0.0, 999.0, realtek) == 0.0,
          "a clip without a video start skipped audio")

    video = root / "direct-audio.video.mkv"
    video.write_bytes(b"raw")
    final = root / "direct-audio.mp4"
    wav = root / "direct-audio.wav"
    wav.write_bytes(b"x" * 100)
    seen = []

    def fake_run(cmd, **kwargs):
        seen.append(cmd)
        Path(cmd[-1]).write_bytes(b"mp4")
        return SimpleNamespace(returncode=0)

    original = (recorder._proc, recorder._recording, recorder._wav,
                recorder._audio_ok, recorder._audio_thread,
                recorder._audio_stop.is_set(), recorder._mic_manual,
                recorder._mic_thread, recorder._manual_segments,
                recorder._manual_first, recorder._manual_video_keep,
                recorder._manual_audio_keep, recorder._icon, recorder._notify,
                recorder._log, recorder.subprocess.run, recorder._video,
                recorder._final, recorder._video_started,
                recorder._audio_from_buffer, recorder._mic_from_buffer,
                recorder._audio_started, recorder._audio_device_name)
    try:
        recorder._proc = None
        recorder._recording = True
        recorder._wav = wav
        recorder._audio_ok = True
        recorder._audio_thread = None
        recorder._mic_manual = False
        recorder._mic_thread = None
        recorder._manual_segments = None
        recorder._manual_first = None
        recorder._manual_video_keep = False
        recorder._manual_audio_keep = False
        recorder._icon = None
        recorder._notify = lambda text: None
        recorder._log = lambda text: None
        recorder.subprocess.run = fake_run
        recorder._video = video
        recorder._final = final
        recorder._video_started = 1000.0
        recorder._audio_started = 999.0
        recorder._audio_device_name = realtek
        recorder._audio_from_buffer = False
        recorder._mic_from_buffer = False
        recorder._stop_locked()
        check(len(seen) == 1, f"direct mux ran {len(seen)} times")
        cmd = seen[0]
        check("-ss" in cmd, f"direct mux did not trim audio: {cmd!r}")
        i = cmd.index("-ss")
        check(cmd[i + 1] == "1.340"
              and cmd[i + 2:i + 4] == ["-i", str(wav)],
              f"direct mux trimmed the wrong input: {cmd!r}")
        check(final.read_bytes() == b"mp4", "direct mux did not save")
    finally:
        (recorder._proc, recorder._recording, recorder._wav,
         recorder._audio_ok, recorder._audio_thread, was_stopped,
         recorder._mic_manual, recorder._mic_thread,
         recorder._manual_segments, recorder._manual_first,
         recorder._manual_video_keep, recorder._manual_audio_keep,
         recorder._icon, recorder._notify, recorder._log,
         recorder.subprocess.run, recorder._video, recorder._final,
         recorder._video_started, recorder._audio_from_buffer,
         recorder._mic_from_buffer, recorder._audio_started,
         recorder._audio_device_name) = original[:23]
        if original[5]:
            recorder._audio_stop.set()
        else:
            recorder._audio_stop.clear()


def test_buffer_audio_tail_uses_device_sync(root):
    import recorder
    dev = recorder._audio_state.get("dev")
    original = (recorder._pcm_tail, recorder._buf_rate,
                recorder._buf_channels, recorder._buf_audio_fh)
    seen = []
    recorder._pcm_tail = (
        lambda pattern, rate, channels, dur, end, sync, cuts=(), files=None:
        seen.append(sync) or root / "tail.wav")
    recorder._buf_rate, recorder._buf_channels = 48000, 2
    recorder._buf_audio_fh = None
    try:
        recorder._audio_state["dev"] = {
            "name": "Speakers (Realtek(R) Audio) [Loopback]"}
        recorder._buffer_audio_tail(5.0, 1000.0)
        recorder._audio_state["dev"] = {
            "name": "Headphones (JBL Tune 720BT) [Loopback]"}
        recorder._buffer_audio_tail(5.0, 1000.0)
    finally:
        recorder._pcm_tail, recorder._buf_rate, \
            recorder._buf_channels, recorder._buf_audio_fh = original
        recorder._audio_state["dev"] = dev
    check(len(seen) == 2, f"buffer tails built {len(seen)} times")
    check(seen[0] == recorder.AUDIO_SYNC_BY_DEVICE["Realtek"]
          and seen[0] > 0.1,
          f"Realtek buffer sync was not the recalibrated value: {seen[0]}")
    check(seen[1] == recorder.AUDIO_SYNC_BY_DEVICE["JBL"],
          f"JBL buffer sync changed: {seen[1]}")


def test_manual_audio_keep(root):
    import recorder
    original_dir = recorder.BUFFER_DIR
    original_keep = recorder._manual_audio_keep
    original_video = recorder._manual_video_keep
    original_segments = recorder._keep_segments
    original_audio = recorder.KEEP_AUDIO_FILES
    recorder.BUFFER_DIR = root / "manual-prune"
    recorder.BUFFER_DIR.mkdir()
    recorder._keep_segments = lambda: 2
    recorder.KEEP_AUDIO_FILES = 2
    try:
        for i in range(4):
            (recorder.BUFFER_DIR / f"aud_{i}.pcm").write_bytes(b"x")
            (recorder.BUFFER_DIR / f"mic_{i}.pcm").write_bytes(b"x")
            (recorder.BUFFER_DIR / f"buf_{i}.mkv").write_bytes(b"x")
        recorder._manual_audio_keep = True
        recorder._manual_video_keep = True
        recorder._prune_buffer()
        check(len(list(recorder.BUFFER_DIR.glob("aud_*.pcm"))) == 4,
              "audio chunks needed by a manual clip were pruned")
        check(len(list(recorder.BUFFER_DIR.glob("mic_*.pcm"))) == 4,
              "mic chunks needed by a manual clip were pruned")
        check(len(list(recorder.BUFFER_DIR.glob("buf_*.mkv"))) == 4,
              "video segments needed by a manual clip were pruned")
        recorder._manual_audio_keep = False
        recorder._manual_video_keep = False
        recorder._prune_buffer()
        check(len(list(recorder.BUFFER_DIR.glob("aud_*.pcm"))) == 2,
              "audio chunks were not pruned after the clip")
        check(len(list(recorder.BUFFER_DIR.glob("mic_*.pcm"))) == 2,
              "mic chunks were not pruned after the clip")
        check(len(list(recorder.BUFFER_DIR.glob("buf_*.mkv"))) == 2,
              "video segments were not pruned after the clip")
    finally:
        recorder.BUFFER_DIR = original_dir
        recorder._manual_audio_keep = original_keep
        recorder._manual_video_keep = original_video
        recorder._keep_segments = original_segments
        recorder.KEEP_AUDIO_FILES = original_audio


def test_manual_clip_uses_buffer(root):
    import recorder
    original = (recorder.BUFFER_DIR, recorder.RECORD_DIR, recorder._buffer_on,
                recorder._buf_audio_thread, recorder._mic_thread,
                recorder._mic_setting, recorder._icon, recorder._notify,
                recorder._log, recorder._recording, recorder._proc,
                recorder._video, recorder._final, recorder._manual_segments,
                recorder._manual_first, recorder._manual_video_keep,
                recorder._manual_audio_keep)
    audio_thread = threading.Thread(target=lambda: time.sleep(30), daemon=True)
    audio_thread.start()
    recorder.BUFFER_DIR = root / "clip-buffer"
    recorder.BUFFER_DIR.mkdir()
    recorder.RECORD_DIR = root / "clip-record"
    recorder.RECORD_DIR.mkdir()
    recorder._buffer_on = True
    recorder._buf_audio_thread = audio_thread
    recorder._mic_thread = None
    recorder._mic_setting = lambda: None
    recorder._icon = None
    recorder._notify = lambda text: None
    recorder._log = lambda text: None
    recorder._proc = None
    recorder._recording = False
    for name in ("buf_1.mkv", "buf_2.mkv"):
        (recorder.BUFFER_DIR / name).write_bytes(b"x")
    try:
        recorder._start()
        check(recorder._recording, "buffer-backed recording did not start")
        check(recorder._proc is None,
              "a second encoder started while the buffer was on")
        check(recorder._manual_video_keep,
              "buffer segments would be pruned during the clip")
        check(recorder._manual_segments
              == set(recorder.BUFFER_DIR.glob("buf_*.mkv")),
              "existing buffer segments were not marked")
        check(recorder._manual_first.name == "buf_2.mkv",
              "newest closed segment was not kept as pre-roll")
        (recorder.BUFFER_DIR / "buf_3.mkv").write_bytes(b"x")
        check([p.name for p in recorder._clip_segments(
                  recorder._closed_segments(), recorder._manual_segments,
                  recorder._manual_first)]
              == ["buf_2.mkv", "buf_3.mkv"],
              "clip segments did not start at the pre-roll segment")
    finally:
        (recorder.BUFFER_DIR, recorder.RECORD_DIR, recorder._buffer_on,
         recorder._buf_audio_thread, recorder._mic_thread,
         recorder._mic_setting, recorder._icon, recorder._notify,
         recorder._log, recorder._recording, recorder._proc,
         recorder._video, recorder._final, recorder._manual_segments,
         recorder._manual_first, recorder._manual_video_keep,
         recorder._manual_audio_keep) = original


def test_clip_segments_edges(root):
    import recorder
    first = root / "buf_2.mkv"
    later = root / "buf_3.mkv"
    first.write_bytes(b"x")
    later.write_bytes(b"x")
    check(recorder._clip_segments([first, later], set(), None)
          == [first, later],
          "a clip dropped segments when no pre-roll was known")
    check(recorder._clip_segments([first, later], {first}, first)
          == [first, later],
          "a pre-roll segment already in the list was duplicated")
    missing = root / "buf_9.mkv"
    check(recorder._clip_segments([first, later], set(), missing)
          == [first, later],
          "a vanished pre-roll segment was added to the clip")


def test_manual_save_holds_the_save_lock(root):
    import recorder
    original = (recorder._proc, recorder._recording, recorder._audio_thread,
                recorder._mic_manual, recorder._manual_segments,
                recorder._manual_first, recorder._manual_video_keep,
                recorder._manual_audio_keep, recorder._icon,
                recorder._save_buffer_recording, recorder._save_lock,
                recorder._audio_stop.is_set())
    recorder._proc = None
    recorder._recording = True
    recorder._audio_thread = None
    recorder._mic_manual = False
    recorder._manual_segments = set()
    recorder._manual_first = None
    recorder._manual_video_keep = True
    recorder._manual_audio_keep = True
    recorder._icon = None
    recorder._save_lock = threading.Lock()
    held = []
    recorder._save_buffer_recording = lambda: held.append(
        recorder._save_lock.locked())
    try:
        recorder._stop()
        check(held == [True], "the clip save did not hold the buffer lock")
        check(not recorder._save_lock.locked(), "the clip save leaked the lock")
        check(not recorder._manual_video_keep,
              "a stopped clip kept the buffer files forever")
    finally:
        (recorder._proc, recorder._recording, recorder._audio_thread,
         recorder._mic_manual, recorder._manual_segments,
         recorder._manual_first, recorder._manual_video_keep,
         recorder._manual_audio_keep, recorder._icon,
         recorder._save_buffer_recording, recorder._save_lock) = original[:11]
        recorder._audio_stop.set() if original[11] else recorder._audio_stop.clear()


def test_stop_keeps_video_when_rename_fails(root):
    import recorder
    video = root / "stop-raw.video.mkv"
    video.write_bytes(b"raw video")
    final = root / "stop-clip.mp4"
    part = final.with_name(final.stem + ".part.mp4")
    original = (recorder._proc, recorder._recording, recorder._wav,
                recorder._audio_ok, recorder._audio_thread,
                recorder._mic_manual, recorder._manual_segments,
                recorder._manual_first, recorder._manual_video_keep,
                recorder._manual_audio_keep, recorder._video, recorder._final,
                recorder._video_started, recorder._audio_from_buffer,
                recorder._mic_from_buffer, recorder._icon,
                recorder._notify, recorder._log, recorder.subprocess.run,
                recorder.os.replace, recorder._audio_stop.is_set())
    notices, logs = [], []
    recorder._proc = None
    recorder._recording = True
    recorder._wav = None
    recorder._audio_ok = False
    recorder._audio_thread = None
    recorder._mic_manual = False
    recorder._manual_segments = None
    recorder._manual_first = None
    recorder._manual_video_keep = False
    recorder._manual_audio_keep = False
    recorder._video = video
    recorder._final = final
    recorder._video_started = 0.0
    recorder._audio_from_buffer = False
    recorder._mic_from_buffer = False
    recorder._icon = None
    recorder._notify = notices.append
    recorder._log = logs.append

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"muxed")
        return SimpleNamespace(returncode=0)

    recorder.subprocess.run = fake_run
    recorder.os.replace = lambda src, dst: (
        _ for _ in ()).throw(OSError("target locked"))
    try:
        recorder._stop_locked()
        check(not part.exists(), "failed rename left the part file behind")
        check(not final.exists(), "a broken clip was published anyway")
        fallback = final.with_suffix(".mkv")
        check(fallback.read_bytes() == b"raw video",
              "a failed rename lost the recording")
        check(any("Saved" in text and ".mkv" in text for text in notices),
              f"no fallback notice: {notices!r}")
    finally:
        (recorder._proc, recorder._recording, recorder._wav,
         recorder._audio_ok, recorder._audio_thread,
         recorder._mic_manual, recorder._manual_segments,
         recorder._manual_first, recorder._manual_video_keep,
         recorder._manual_audio_keep, recorder._video, recorder._final,
         recorder._video_started, recorder._audio_from_buffer,
         recorder._mic_from_buffer, recorder._icon,
         recorder._notify, recorder._log, recorder.subprocess.run,
         recorder.os.replace) = original[:20]
        recorder._audio_stop.set() if original[20] else recorder._audio_stop.clear()


def test_stop_waits_for_killed_encoder(root):
    import recorder
    video = root / "wait-raw.video.mkv"
    video.write_bytes(b"raw video")
    final = root / "wait-clip.mp4"
    events = []

    class FakeProc:
        def __init__(self):
            self.stdin = SimpleNamespace(write=self.write, flush=lambda: None)
            self.killed = False

        def write(self, data):
            events.append("write")
            raise OSError("broken pipe")

        def poll(self):
            return None

        def kill(self):
            self.killed = True
            events.append("kill")

        def wait(self, timeout=None):
            events.append("wait")
            return 0

    proc = FakeProc()

    def fake_run(cmd, **kwargs):
        events.append("mux")
        Path(cmd[-1]).write_bytes(b"muxed")
        return SimpleNamespace(returncode=0)

    original = (recorder._proc, recorder._recording, recorder._wav,
                recorder._audio_ok, recorder._audio_thread,
                recorder._mic_manual, recorder._mic_thread,
                recorder._manual_segments, recorder._manual_first,
                recorder._manual_video_keep, recorder._manual_audio_keep,
                recorder._video, recorder._final, recorder._video_started,
                recorder._audio_from_buffer, recorder._mic_from_buffer,
                recorder._icon, recorder._notify, recorder._log,
                recorder.subprocess.run, recorder._audio_stop.is_set(),
                recorder._mic_stop.is_set())
    notices, logs = [], []
    recorder._proc = proc
    recorder._recording = True
    recorder._wav = None
    recorder._audio_ok = False
    recorder._audio_thread = None
    recorder._mic_manual = False
    recorder._mic_thread = None
    recorder._manual_segments = None
    recorder._manual_first = None
    recorder._manual_video_keep = False
    recorder._manual_audio_keep = False
    recorder._video = video
    recorder._final = final
    recorder._video_started = 0.0
    recorder._audio_from_buffer = False
    recorder._mic_from_buffer = False
    recorder._icon = None
    recorder._notify = notices.append
    recorder._log = logs.append
    recorder.subprocess.run = fake_run
    try:
        recorder._stop_locked()
    finally:
        (recorder._proc, recorder._recording, recorder._wav,
         recorder._audio_ok, recorder._audio_thread, recorder._mic_manual,
         recorder._mic_thread, recorder._manual_segments,
         recorder._manual_first, recorder._manual_video_keep,
         recorder._manual_audio_keep, recorder._video, recorder._final,
         recorder._video_started, recorder._audio_from_buffer,
         recorder._mic_from_buffer, recorder._icon, recorder._notify,
         recorder._log, recorder.subprocess.run) = original[:20]
        for event, was_set in ((recorder._audio_stop, original[20]),
                               (recorder._mic_stop, original[21])):
            event.set() if was_set else event.clear()
    check(proc.killed, "a failed graceful stop did not kill the encoder")
    check("wait" in events,
          f"the killed encoder was never waited for: {events!r}")
    if "mux" in events:
        check(events.index("wait") < events.index("mux"),
              f"mux ran before the killed encoder finished: {events!r}")
    check(final.read_bytes() == b"muxed",
          "the stopped recording was not saved")
    check(not video.exists(), "the raw video was left behind after the mux")


def test_buffer_save_keeps_clip_when_rename_fails(root):
    import recorder
    seg = root / "buf-save.mkv"
    seg.write_bytes(b"segment")
    extra = root / "buf-save2.mkv"
    extra.write_bytes(b"segment")
    final = root / "save-clip.mp4"
    state = {"calls": 0}

    def closed():
        state["calls"] += 1
        return [seg] if state["calls"] == 1 else [seg, extra]

    def mux(chosen, listfile, part):
        part.write_bytes(b"muxed")
        return 10.0

    def concat(chosen, listfile, out):
        out.write_bytes(b"muxed")
        return True

    original = (recorder._closed_segments, recorder._mux_buffer_segments,
                recorder._concat_only, recorder.os, recorder._log,
                recorder._notify, recorder._final, recorder._manual_segments,
                recorder._manual_first, recorder._auto_send)
    recorder._closed_segments = closed
    recorder._mux_buffer_segments = mux
    recorder._concat_only = concat
    recorder.os = SimpleNamespace(
        replace=lambda src, dst: (_ for _ in ()).throw(OSError("locked")))
    notices, logs, sent = [], [], []
    recorder._log = logs.append
    recorder._notify = notices.append
    recorder._final = final
    recorder._manual_segments = set()
    recorder._manual_first = None
    recorder._auto_send = sent.append
    try:
        try:
            recorder._save_buffer_recording()
        except OSError:
            pass  # a failed rename must be handled, not raised
        fallback = final.with_suffix(".mkv")
        check(fallback.read_bytes() == b"muxed",
              "a failed rename lost the finished clip")
        check(not final.exists(), "a broken clip was published anyway")
        check(any(".mkv" in text for text in notices),
              f"no fallback notice: {notices!r}")
        check(sent == [fallback],
              f"rename-failed fallback was not auto-sent: {sent!r}")
    finally:
        (recorder._closed_segments, recorder._mux_buffer_segments,
         recorder._concat_only, recorder.os, recorder._log,
         recorder._notify, recorder._final, recorder._manual_segments,
         recorder._manual_first, recorder._auto_send) = original


def test_replay_save_keeps_clip_when_rename_fails(root):
    import recorder
    seg = root / "replay-save.mkv"
    seg.write_bytes(b"segment")
    old = time.time() - 5
    os.utime(seg, (old, old))
    replay = root / "replay"
    replay.mkdir()

    def mux(chosen, listfile, part):
        part.write_bytes(b"muxed")
        return 10.0

    def concat(chosen, listfile, out):
        out.write_bytes(b"muxed")
        return True

    original = (recorder._closed_segments, recorder._mux_buffer_segments,
                recorder._concat_only, recorder.os, recorder._log,
                recorder._notify, recorder.REPLAY_DIR, recorder.BUFFER_DIR,
                recorder.OUT_DIR, recorder._buffer_on, recorder._quitting,
                recorder._save_lock)
    notices, logs = [], []
    recorder._closed_segments = lambda: [seg]
    recorder._mux_buffer_segments = mux
    recorder._concat_only = concat
    recorder.os = SimpleNamespace(
        replace=lambda src, dst: (_ for _ in ()).throw(OSError("locked")))
    recorder._log = logs.append
    recorder._notify = notices.append
    recorder.REPLAY_DIR = replay
    recorder.BUFFER_DIR = root
    recorder.OUT_DIR = root
    recorder._buffer_on = True
    recorder._quitting = False
    recorder._save_lock = threading.Lock()
    try:
        recorder._save_replay()
    finally:
        (recorder._closed_segments, recorder._mux_buffer_segments,
         recorder._concat_only, recorder.os, recorder._log,
         recorder._notify, recorder.REPLAY_DIR, recorder.BUFFER_DIR,
         recorder.OUT_DIR, recorder._buffer_on, recorder._quitting,
         recorder._save_lock) = original
    kept = list(replay.glob("*_replay.mkv"))
    check(len(kept) == 1 and kept[0].read_bytes() == b"muxed",
          "a failed replay rename lost the finished clip")
    check(not list(replay.glob("*_replay.mp4")),
          "a replay whose rename failed was published anyway")
    check(any(".mkv" in text for text in notices),
          f"no replay fallback notice: {notices!r}")


def test_mux_mic_failure_cleans_audio(root):
    import recorder
    seg = root / "buf_mic_mux.mkv"
    seg.write_bytes(b"segment")
    part = root / "mic-mux.part.mp4"
    wav = root / "mic-mux.wav"
    wav.write_bytes(b"wav")
    original = (recorder._buffer_audio_tail, recorder._mic_tail,
                recorder._segment_durations)

    def mic_fail(*args, **kwargs):
        raise OSError("mic pcm is gone")

    recorder._buffer_audio_tail = lambda dur, end, manual=False, cuts=(): wav
    recorder._mic_tail = mic_fail
    recorder._segment_durations = lambda parts: [2.0]
    try:
        try:
            recorder._mux_buffer_segments([seg], root / "mic-mux.txt", part)
        except OSError:
            pass
        else:
            raise AssertionError("a mic failure did not stop the mux")
        check(not wav.exists(), "a mic failure leaked the loopback wav")
    finally:
        (recorder._buffer_audio_tail, recorder._mic_tail,
         recorder._segment_durations) = original


def test_mux_failure_cleans_audio_tails(root):
    import recorder
    video = root / "mux-raw.video.mkv"
    video.write_bytes(b"raw video")
    final = root / "mux-clip.mp4"
    wav = root / "mux-clip.wav"
    wav.write_bytes(b"wav tail")
    mic = root / "tail_mux.wav"
    mic.write_bytes(b"mic tail")
    original = (recorder._proc, recorder._recording, recorder._wav,
                recorder._audio_ok, recorder._audio_thread,
                recorder._mic_manual, recorder._manual_segments,
                recorder._manual_first, recorder._manual_video_keep,
                recorder._manual_audio_keep, recorder._video, recorder._final,
                recorder._video_started, recorder._audio_from_buffer,
                recorder._mic_from_buffer, recorder._icon,
                recorder._notify, recorder._log, recorder.subprocess.run,
                recorder._probe_duration, recorder._manual_end_time,
                recorder._mic_tail, recorder._audio_stop.is_set())
    notices = []
    recorder._proc = None
    recorder._recording = True
    recorder._wav = wav
    recorder._audio_ok = True
    recorder._audio_thread = None
    recorder._mic_manual = False
    recorder._manual_segments = None
    recorder._manual_first = None
    recorder._manual_video_keep = False
    recorder._manual_audio_keep = False
    recorder._video = video
    recorder._final = final
    recorder._video_started = 0.0
    recorder._audio_from_buffer = False
    recorder._mic_from_buffer = True
    recorder._icon = None
    recorder._notify = notices.append
    recorder._log = lambda text: None
    recorder._probe_duration = lambda path: 10.0
    recorder._manual_end_time = lambda path, dur, started: time.time()
    recorder._mic_tail = lambda dur, end, manual=True: mic
    recorder.subprocess.run = lambda cmd, **kwargs: SimpleNamespace(
        returncode=1)
    try:
        recorder._stop_locked()
        check(not wav.exists(), "a failed mux left the loopback wav behind")
        check(not mic.exists(), "a failed mux left the mic tail behind")
        fallback = final.with_suffix(".mkv")
        check(fallback.read_bytes() == b"raw video",
              "a failed mux lost the recording")
    finally:
        (recorder._proc, recorder._recording, recorder._wav,
         recorder._audio_ok, recorder._audio_thread,
         recorder._mic_manual, recorder._manual_segments,
         recorder._manual_first, recorder._manual_video_keep,
         recorder._manual_audio_keep, recorder._video, recorder._final,
         recorder._video_started, recorder._audio_from_buffer,
         recorder._mic_from_buffer, recorder._icon, recorder._notify,
         recorder._log, recorder.subprocess.run, recorder._probe_duration,
         recorder._manual_end_time, recorder._mic_tail) = original[:22]
        recorder._audio_stop.set() if original[22] else recorder._audio_stop.clear()


def test_buffer_mux_timeout_still_saves_video(root):
    import recorder
    seg = root / "buf-timeout.mkv"
    seg.write_bytes(b"segment")
    final = root / "timeout-clip.mp4"
    wav = root / "timeout-tail.wav"
    wav.write_bytes(b"wav")
    calls = {"closed": 0}

    def closed():
        calls["closed"] += 1
        return [seg] if calls["closed"] == 1 else [seg, root / "buf-2.mkv"]

    def concat(chosen, listfile, out):
        out.write_bytes(b"video only")
        return True

    def timeout_run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 0))

    original = (recorder.BUFFER_DIR, recorder._closed_segments,
                recorder._segment_durations, recorder._buffer_audio_tail,
                recorder._mic_tail, recorder._concat_only,
                recorder.subprocess.run, recorder._log, recorder._notify,
                recorder._final, recorder._manual_segments,
                recorder._manual_first)
    logs, notices = [], []
    recorder.BUFFER_DIR = root
    recorder._closed_segments = closed
    recorder._segment_durations = lambda parts: [2.0]
    recorder._buffer_audio_tail = lambda dur, end, manual=False, cuts=(): wav
    recorder._mic_tail = lambda dur, end, manual=False, cuts=(): None
    recorder._concat_only = concat
    recorder.subprocess.run = timeout_run
    recorder._log = logs.append
    recorder._notify = notices.append
    recorder._final = final
    recorder._manual_segments = set()
    recorder._manual_first = None
    try:
        recorder._save_buffer_recording()
    finally:
        (recorder.BUFFER_DIR, recorder._closed_segments,
         recorder._segment_durations, recorder._buffer_audio_tail,
         recorder._mic_tail, recorder._concat_only,
         recorder.subprocess.run, recorder._log, recorder._notify,
         recorder._final, recorder._manual_segments,
         recorder._manual_first) = original
    fallback = final.with_suffix(".mkv")
    check(fallback.read_bytes() == b"video only",
          "a mux timeout lost the recorded video")
    check(any("buffer mux timed out" in line for line in logs),
          f"mux timeout was not logged: {logs!r}")
    check(not wav.exists(), "a mux timeout leaked the audio tail")
    check(any(".mkv" in text for text in notices),
          f"no fallback notice after mux timeout: {notices!r}")
    check(not final.exists()
          and not final.with_name(final.stem + ".part.mp4").exists(),
          "a timed-out mux left a broken clip")


def test_screenshot_recreates_shot_folder(root):
    import recorder
    shots = root / "missing-screenshots"
    original = (recorder.SHOT_DIR, recorder.subprocess.run,
                recorder._notify, recorder._log)
    notices = []

    def fake_run(cmd, **kwargs):
        dest = Path(cmd[-1])
        if not dest.parent.is_dir():
            return SimpleNamespace(returncode=1)
        dest.write_bytes(b"png")
        return SimpleNamespace(returncode=0)

    recorder.SHOT_DIR = shots
    recorder.subprocess.run = fake_run
    recorder._notify = notices.append
    recorder._log = lambda text: None
    try:
        recorder._take_screenshot()
        check(shots.is_dir(),
              "a missing Screenshots folder was not recreated")
        check(any(p.suffix == ".png" and ".part." not in p.name
                  for p in shots.iterdir()),
              "a screenshot was not saved into the new folder")
        check(any(text.startswith("Screenshot saved") for text in notices),
              f"no saved notice: {notices!r}")
    finally:
        (recorder.SHOT_DIR, recorder.subprocess.run, recorder._notify,
         recorder._log) = original


def test_screenshot_reports_blocked_folder(root):
    import recorder
    blocked = root / "blocked-screenshots"
    blocked.write_text("not a folder")
    original = (recorder.SHOT_DIR, recorder._notify, recorder._log)
    notices = []
    recorder.SHOT_DIR = blocked
    recorder._notify = notices.append
    recorder._log = lambda text: None
    try:
        recorder._take_screenshot()
        check(any("failed" in text for text in notices),
              f"no failure notice for a blocked folder: {notices!r}")
    finally:
        (recorder.SHOT_DIR, recorder._notify, recorder._log) = original


def test_start_recreates_record_folder(root):
    import recorder
    recordings = root / "missing-recordings"
    original = (recorder.RECORD_DIR, recorder._audio_loop, recorder._mic_setting,
                recorder._encoder, recorder._capture_fps,
                recorder._video_bitrate, recorder._has_room,
                recorder.subprocess.Popen, recorder._notify, recorder._log,
                recorder._icon, recorder._recording, recorder._proc,
                recorder._audio_from_buffer, recorder._mic_from_buffer,
                recorder._mic_manual, recorder._manual_audio_keep,
                recorder._manual_video_keep, recorder._manual_segments,
                recorder._manual_first, recorder._audio_ok, recorder._final,
                recorder._wav, recorder._video, recorder._audio_stop.is_set(),
                recorder._mic_stop.is_set(), recorder._audio_ready.is_set())

    def audio_stub():
        recorder._audio_ready.set()
        recorder._audio_stop.wait(3)

    def no_popen(*args, **kwargs):
        raise OSError("ffmpeg is missing")

    recorder.RECORD_DIR = recordings
    recorder._audio_loop = audio_stub
    recorder._mic_setting = lambda: None
    recorder._encoder = lambda: "libx265"
    recorder._capture_fps = lambda encoder: 60
    recorder._video_bitrate = lambda: 80
    recorder._has_room = lambda folder, need: True
    recorder.subprocess.Popen = no_popen
    recorder._notify = lambda text: None
    recorder._log = lambda text: None
    recorder._icon = None
    recorder._recording = False
    recorder._proc = None
    recorder._audio_from_buffer = recorder._mic_from_buffer = False
    recorder._mic_manual = False
    recorder._audio_stop.clear()
    recorder._mic_stop.clear()
    try:
        recorder._start()
        check(recordings.is_dir(),
              "a missing Recordings folder was not recreated")
    finally:
        (recorder.RECORD_DIR, recorder._audio_loop, recorder._mic_setting,
         recorder._encoder, recorder._capture_fps, recorder._video_bitrate,
         recorder._has_room, recorder.subprocess.Popen, recorder._notify,
         recorder._log, recorder._icon, recorder._recording, recorder._proc,
         recorder._audio_from_buffer, recorder._mic_from_buffer,
         recorder._mic_manual, recorder._manual_audio_keep,
         recorder._manual_video_keep, recorder._manual_segments,
         recorder._manual_first, recorder._audio_ok, recorder._final,
         recorder._wav, recorder._video) = original[:24]
        for event, was_set in ((recorder._audio_stop, original[24]),
                               (recorder._mic_stop, original[25]),
                               (recorder._audio_ready, original[26])):
            event.set() if was_set else event.clear()


def test_start_reports_blocked_folder(root):
    import recorder
    folder = root / "blocked-start"
    folder.mkdir()
    blocked = folder / "not-a-folder"
    blocked.write_text("x")
    original = (recorder.BUFFER_DIR, recorder.RECORD_DIR, recorder._notify,
                recorder._log, recorder._recording)
    notices, logs = [], []
    recorder._notify = notices.append
    recorder._log = logs.append
    recorder._recording = False
    try:
        for attr, good in (("BUFFER_DIR", "RECORD_DIR"),
                           ("RECORD_DIR", "BUFFER_DIR")):
            setattr(recorder, attr, blocked)
            other = folder / f"good-{attr}"
            other.mkdir()
            setattr(recorder, good, other)
            notices.clear()
            try:
                recorder._start()
            except OSError as e:
                raise AssertionError(f"blocked {attr} raised {e!r}")
            check(any("could not start" in n for n in notices),
                  f"blocked {attr} gave no notice: {notices!r}")
            check(not recorder._recording,
                  f"blocked {attr} marked the recorder recording")
    finally:
        (recorder.BUFFER_DIR, recorder.RECORD_DIR, recorder._notify,
         recorder._log, recorder._recording) = original


def test_failed_start_stops_capture(root):
    import recorder
    original = (recorder._mic_loop, recorder._audio_loop, recorder._mic_setting,
                recorder._encoder, recorder._capture_fps,
                recorder._video_bitrate, recorder._has_room,
                recorder.subprocess.Popen, recorder._notify, recorder._log,
                recorder._recording, recorder._proc, recorder._mic_thread,
                recorder._audio_thread, recorder._audio_from_buffer,
                recorder._mic_from_buffer, recorder._mic_manual,
                recorder._manual_audio_keep, recorder._manual_video_keep,
                recorder._manual_segments, recorder._manual_first,
                recorder._audio_ok, recorder._audio_stop.is_set(),
                recorder._mic_stop.is_set(), recorder._icon, recorder._final,
                recorder._video, recorder._wav)
    started = []

    def mic_loop():
        recorder._mic_ready.set()
        recorder._mic_stop.wait(3)

    def audio_loop():
        started.append(recorder._wav)
        recorder._wav.write_bytes(b"captured")
        recorder._audio_ready.set()
        recorder._audio_stop.wait(3)

    def no_popen(*args, **kwargs):
        raise OSError("ffmpeg is missing")

    recorder._mic_loop = mic_loop
    recorder._audio_loop = audio_loop
    recorder._mic_setting = lambda: "Test Mic"
    recorder._encoder = lambda: "libx265"
    recorder._capture_fps = lambda encoder: 60
    recorder._video_bitrate = lambda: 80
    recorder._has_room = lambda folder, need: True
    recorder.subprocess.Popen = no_popen
    recorder._notify = lambda text: None
    recorder._log = lambda text: None
    recorder._icon = None
    recorder._recording = False
    recorder._mic_thread = recorder._audio_thread = None
    recorder._audio_from_buffer = recorder._mic_from_buffer = False
    recorder._mic_manual = False
    recorder._audio_stop.clear()
    recorder._mic_stop.clear()
    try:
        try:
            recorder._start()
        except OSError:
            pass  # the fix reports the failure instead of raising
        check(recorder._audio_stop.is_set(),
              "a failed start left loopback capture running")
        check(recorder._mic_stop.is_set(),
              "a failed start left the microphone running")
        for thread in (recorder._audio_thread, recorder._mic_thread):
            if thread is not None:
                thread.join(2)
        check(not recorder._recording,
              "a failed start marked the recorder as recording")
        for wav in started:
            check(not wav.exists(), "a failed start left an orphan wav")
    finally:
        (recorder._mic_loop, recorder._audio_loop, recorder._mic_setting,
         recorder._encoder, recorder._capture_fps, recorder._video_bitrate,
         recorder._has_room, recorder.subprocess.Popen, recorder._notify,
         recorder._log, recorder._recording, recorder._proc,
         recorder._mic_thread, recorder._audio_thread,
         recorder._audio_from_buffer, recorder._mic_from_buffer,
         recorder._mic_manual, recorder._manual_audio_keep,
         recorder._manual_video_keep, recorder._manual_segments,
         recorder._manual_first, recorder._audio_ok) = original[:22]
        recorder._icon, recorder._final, recorder._video, recorder._wav = \
            original[24:28]
        for event, was_set in ((recorder._audio_stop, original[22]),
                               (recorder._mic_stop, original[23])):
            event.set() if was_set else event.clear()
        for wav in started:
            try:
                wav.unlink(missing_ok=True)
            except OSError:
                pass


def test_failed_start_releases_buffer_audio_claim(root):
    import recorder
    buffer_running = threading.Event()
    buffer_stop = threading.Event()

    def mic_loop():
        recorder._mic_ready.set()
        recorder._mic_stop.wait(3)

    def buffer_audio_loop():
        buffer_running.set()
        buffer_stop.wait(3)

    def no_popen(*args, **kwargs):
        raise OSError("ffmpeg is missing")

    buffer_thread = threading.Thread(target=buffer_audio_loop, daemon=True)
    buffer_thread.start()
    check(buffer_running.wait(1), "fake buffer audio thread did not start")
    original = (recorder.BUFFER_DIR, recorder.RECORD_DIR, recorder._mic_loop,
                recorder._mic_setting, recorder._encoder,
                recorder._capture_fps, recorder._video_bitrate,
                recorder._has_room, recorder._closed_segments,
                recorder.subprocess.Popen, recorder._notify, recorder._log,
                recorder._icon, recorder._recording, recorder._proc,
                recorder._final, recorder._wav, recorder._video,
                recorder._video_started, recorder._mic_thread,
                recorder._audio_thread, recorder._buf_audio_thread,
                recorder._buffer_on, recorder._audio_from_buffer,
                recorder._mic_from_buffer, recorder._mic_manual,
                recorder._manual_audio_keep, recorder._manual_video_keep,
                recorder._manual_segments, recorder._manual_first,
                recorder._audio_ok, recorder._audio_stop.is_set(),
                recorder._mic_stop.is_set(), recorder._audio_ready.is_set())
    notices, logs = [], []
    recorder.BUFFER_DIR = root / "failed-buffer"
    recorder.RECORD_DIR = root / "failed-record"
    recorder._mic_loop = mic_loop
    recorder._mic_setting = lambda: "Test Mic"
    recorder._encoder = lambda: "libx265"
    recorder._capture_fps = lambda encoder: 60
    recorder._video_bitrate = lambda: 80
    recorder._has_room = lambda folder, need: True
    recorder._closed_segments = lambda: []
    recorder.subprocess.Popen = no_popen
    recorder._notify = notices.append
    recorder._log = logs.append
    recorder._icon = None
    recorder._recording = False
    recorder._proc = None
    recorder._mic_thread = None
    recorder._audio_thread = None
    recorder._buf_audio_thread = buffer_thread
    # Buffer off: a failed direct start must still leave its audio thread alone.
    recorder._buffer_on = False
    recorder._audio_from_buffer = False
    recorder._mic_from_buffer = False
    recorder._mic_manual = False
    recorder._manual_audio_keep = False
    recorder._manual_video_keep = False
    recorder._manual_segments = None
    recorder._manual_first = None
    recorder._audio_ok = False
    recorder._audio_stop.clear()
    recorder._mic_stop.clear()
    try:
        recorder._start()
        mic_thread = recorder._mic_thread
        check(recorder._manual_audio_keep is False,
              "a failed start kept audio chunks from ever being pruned")
        check(mic_thread is not None and not mic_thread.is_alive(),
              "a failed start left the mic thread running")
        check(recorder._mic_stop.is_set(),
              "a failed start left the mic stop event clear")
        check(buffer_thread.is_alive(),
              "a failed start stopped the running buffer audio")
        check(any("could not start" in text.lower() for text in notices),
              f"the failed start was not reported: {notices!r}")
    finally:
        buffer_stop.set()
        buffer_thread.join(2)
        (recorder.BUFFER_DIR, recorder.RECORD_DIR, recorder._mic_loop,
         recorder._mic_setting, recorder._encoder, recorder._capture_fps,
         recorder._video_bitrate, recorder._has_room,
         recorder._closed_segments, recorder.subprocess.Popen,
         recorder._notify, recorder._log, recorder._icon,
         recorder._recording, recorder._proc, recorder._final,
         recorder._wav, recorder._video, recorder._video_started,
         recorder._mic_thread, recorder._audio_thread,
         recorder._buf_audio_thread, recorder._buffer_on,
         recorder._audio_from_buffer, recorder._mic_from_buffer,
         recorder._mic_manual, recorder._manual_audio_keep,
         recorder._manual_video_keep, recorder._manual_segments,
         recorder._manual_first, recorder._audio_ok) = original[:31]
        for event, was_set in ((recorder._audio_stop, original[31]),
                               (recorder._mic_stop, original[32]),
                               (recorder._audio_ready, original[33])):
            event.set() if was_set else event.clear()


def test_buffer_failure_stops_audio(root):
    import recorder
    original = (recorder._log, recorder._notify, recorder._buffer_on,
                recorder._buffer_thread, recorder._buf_audio_thread,
                recorder._mic_thread, recorder._buffer_stop.is_set(),
                recorder._buf_audio_stop.is_set(), recorder._mic_stop.is_set())
    recorder._log = lambda text: None
    recorder._notify = lambda text: None
    recorder._buffer_thread = None
    recorder._buf_audio_thread = None
    recorder._mic_thread = None
    recorder._buffer_on = True
    recorder._buffer_stop.clear()
    recorder._buf_audio_stop.clear()
    recorder._mic_stop.clear()
    try:
        recorder._buffer_fail("broken", "broken")
        check(recorder._buf_audio_stop.is_set(),
              "fatal buffer exit left loopback audio running")
        check(recorder._mic_stop.is_set(),
              "fatal buffer exit left the mic running")
        check(not recorder._buffer_on, "fatal buffer exit stayed marked on")
    finally:
        recorder._log, recorder._notify = original[0], original[1]
        recorder._buffer_on = original[2]
        recorder._buffer_thread = original[3]
        recorder._buf_audio_thread = original[4]
        recorder._mic_thread = original[5]
        for event, was_set in ((recorder._buffer_stop, original[6]),
                               (recorder._buf_audio_stop, original[7]),
                               (recorder._mic_stop, original[8])):
            event.set() if was_set else event.clear()


def test_replay_off_starts_buffer(root):
    import recorder
    original = (recorder._buffer_on, recorder._buffer_start, recorder._notify,
                recorder._log, recorder._save_lock, recorder._recover_lock,
                recorder._quitting)
    calls, notices = [], []
    recorder._buffer_on = False
    recorder._buffer_start = lambda: calls.append(True) or True
    recorder._notify = notices.append
    recorder._log = lambda text: None
    recorder._save_lock = threading.Lock()
    recorder._recover_lock = threading.Lock()
    recorder._quitting = False
    try:
        recorder._save_replay()
        check(calls == [True], "Alt+P did not restart a stopped buffer")
        check(notices and "starting" in notices[-1].lower(),
              f"Alt+P off message {notices!r}")
    finally:
        (recorder._buffer_on, recorder._buffer_start, recorder._notify,
         recorder._log, recorder._save_lock, recorder._recover_lock,
         recorder._quitting) = original


def test_recover_buffer_stops_after_quit(root):
    import recorder
    original = (recorder._quitting, recorder._recording, recorder._buffer_on,
                recorder._buffer_start, recorder._notify, recorder._recover_lock,
                recorder._save_lock)
    calls, notices = [], []
    recorder._quitting = True
    recorder._recording = False
    recorder._buffer_on = False
    real_start = recorder._buffer_start
    recorder._buffer_start = lambda: calls.append(True) or True
    recorder._notify = notices.append
    recorder._recover_lock = threading.Lock()
    recorder._save_lock = threading.Lock()
    try:
        recorder._recover_buffer()
        recorder._save_replay()
        check(not calls, "replay buffer restarted after quit")
        check(notices == [], f"notified during quit: {notices!r}")
        check(real_start() is False, "buffer start ignored quit")
        check(not recorder._buffer_on,
              "buffer marked itself on after quit")
    finally:
        (recorder._quitting, recorder._recording, recorder._buffer_on,
         recorder._buffer_start, recorder._notify, recorder._recover_lock,
         recorder._save_lock) = original


def test_replay_off_during_recording(root):
    import recorder
    original = (recorder._recording, recorder._buffer_start,
                recorder._notify, recorder._save_lock, recorder._recover_lock)
    calls, notices = [], []
    recorder._recording = True
    recorder._buffer_start = lambda: calls.append(True) or True
    recorder._notify = notices.append
    recorder._save_lock = threading.Lock()
    recorder._recover_lock = threading.Lock()
    try:
        recorder._recover_buffer()
        check(not calls, "replay buffer started under a direct recording")
        check(notices == ["Stop the recording before changing the buffer"],
              f"recover message {notices!r}")
    finally:
        (recorder._recording, recorder._buffer_start,
         recorder._notify, recorder._save_lock, recorder._recover_lock) = original


def test_screenshot_cleanup_failure(root):
    import recorder
    original = (recorder.subprocess.run, recorder._notify, Path.unlink)
    notices = []
    recorder.subprocess.run = lambda *a, **k: (
        _ for _ in ()).throw(OSError("capture failed"))
    recorder._notify = notices.append

    def locked(self, missing_ok=False):
        raise PermissionError("still held")

    Path.unlink = locked
    try:
        recorder._take_screenshot()
        check(notices == ["Screenshot failed - see recorder.log"],
              f"a locked part file hid the failure: {notices!r}")
    finally:
        recorder.subprocess.run, recorder._notify, Path.unlink = original


def test_screenshot_runs_one_at_a_time(root):
    import recorder
    original = (recorder.SHOT_DIR, recorder.subprocess.run, recorder._notify,
                recorder._log, recorder._shot_lock)
    recorder.SHOT_DIR = root
    recorder._shot_lock = threading.Lock()
    notices, calls = [], []
    recorder._notify = notices.append
    recorder._log = lambda text: None
    started = threading.Event()
    release = threading.Event()

    def run(*args, **kwargs):
        calls.append(True)
        started.set()
        release.wait(5)
        return SimpleNamespace(returncode=1)

    recorder.subprocess.run = run
    first = threading.Thread(target=recorder._take_screenshot, daemon=True)
    try:
        first.start()
        check(started.wait(2), "the first screenshot did not start")
        recorder._take_screenshot()
        check(len(calls) == 1, "a second screenshot ran beside the first")
        check("Screenshot already in progress" in notices,
              f"no busy notice: {notices!r}")
    finally:
        release.set()
        first.join(5)
        (recorder.SHOT_DIR, recorder.subprocess.run, recorder._notify,
         recorder._log, recorder._shot_lock) = original


def test_recording_room_check(root):
    import recorder
    original = recorder.shutil.disk_usage
    try:
        recorder.shutil.disk_usage = lambda path: SimpleNamespace(free=10)
        check(not recorder._has_room(root, 100),
              "low disk space did not block the save")
        recorder.shutil.disk_usage = lambda path: (_ for _ in ()).throw(
            OSError("unavailable"))
        check(recorder._has_room(root, 100),
              "unknown free space should not block the save")
    finally:
        recorder.shutil.disk_usage = original


def test_recording_path_avoids_collisions(root):
    import recorder
    original = recorder.RECORD_DIR
    recorder.RECORD_DIR = root
    stamp = "2026-11-27_01-00-00"
    try:
        check(recorder._recording_path(stamp).name == f"{stamp}.mp4",
              "first recording name changed")
        (root / f"{stamp}.mp4").write_bytes(b"")
        check(recorder._recording_path(stamp).name == f"{stamp}_2.mp4",
              "existing recording would be replaced")
        (root / f"{stamp}_2.part.mp4").write_bytes(b"")
        check(recorder._recording_path(stamp).name == f"{stamp}_3.mp4",
              "in-progress recording would be replaced")
        (root / f"{stamp}_3.mkv").write_bytes(b"")
        check(recorder._recording_path(stamp).name == f"{stamp}_4.mp4",
              "mkv fallback would be replaced")
    finally:
        recorder.RECORD_DIR = original


def test_log_rotation(root):
    import recorder
    original_log = recorder.LOG
    original_max = recorder.LOG_MAX_BYTES
    log = root / "recorder.log"
    recorder.LOG = log
    recorder.LOG_MAX_BYTES = 100
    try:
        log.write_text("x" * 200, encoding="utf-8")
        recorder._log("hello")
        rotated = root / "recorder.log.1"
        check(rotated.exists(), "oversized log was not rotated")
        check(rotated.read_text(encoding="utf-8") == "x" * 200,
              "rotation lost the old log")
        check("hello" in log.read_text(encoding="utf-8"),
              "new log line missing after rotation")
    finally:
        recorder.LOG = original_log
        recorder.LOG_MAX_BYTES = original_max


def test_zero_size_text(root):
    check(studio.size_text(0) == "0 KB", "empty file shown as non-zero")
    check(studio.size_text(1) == "1 KB", "tiny file should round to 1 KB")
    check(studio.size_text(1024) == "1 KB", "1 KB formatted wrong")


def test_folder_open_failure_is_reported(root):
    seen = []
    original_start = studio.os.startfile
    original_exec = studio.QMessageBox.exec
    studio.os.startfile = lambda path: (_ for _ in ()).throw(
        OSError("access denied"))
    studio.QMessageBox.exec = lambda box: seen.append(box.text()) or 0
    try:
        studio.Settings.open_folder(root / "blocked")
    finally:
        studio.os.startfile = original_start
        studio.QMessageBox.exec = original_exec
    check(seen and "access denied" in seen[0],
          f"folder failure not reported: {seen!r}")


def test_replay_text_helpers(root):
    check(studio.minute_bytes(80) == 601_440_000,
          f"minute estimate {studio.minute_bytes(80)!r}")
    check(studio.replay_length_text(60) == "1 minute",
          "one minute is not singular")
    check(studio.replay_length_text(90) == "1 min 30 s",
          "a part minute is not shown")
    check(studio.replay_length_text(120) == "2 minutes",
          "two minutes is not plural")
    check(studio.replay_length_text(0) == "0 minutes",
          "an empty replay length is not shown")
    check(studio.replay_label(60) == "1 min",
          f"minute label {studio.replay_label(60)!r}")
    check(studio.replay_label(90) == "1:30",
          f"90 s label {studio.replay_label(90)!r}")
    check(studio.replay_label(120) == "2 min",
          f"two minute label {studio.replay_label(120)!r}")


def test_bitrate_estimate(root):
    text = studio.bitrate_estimate_text(80, 300)
    check("~574 MB per minute" in text, f"80 Mbps estimate {text!r}")
    check("2.80 GB" in text, f"5 min buffer estimate {text!r}")
    check("Manual recording" in text, f"missing manual estimate {text!r}")
    text = studio.bitrate_estimate_text(200, 60)
    check("~1.40 GB per minute" in text, f"200 Mbps estimate {text!r}")


def test_bitrate_debounce(root):
    import recorder
    values = iter([120, 130, 130, 130, 130])
    original = recorder._video_bitrate
    was_stopped = recorder._buffer_stop.is_set()
    recorder._video_bitrate = lambda: next(values, 130)
    recorder._buffer_stop.clear()
    try:
        check(recorder._bitrate_settled(80, wait=0.05) == 130,
              "bitrate debounce restarted on an intermediate value")
        check(recorder._bitrate_settled(130, wait=0.05) is None,
              "an unchanged bitrate restarted the buffer")
    finally:
        recorder._video_bitrate = original
        if was_stopped:
            recorder._buffer_stop.set()
        else:
            recorder._buffer_stop.clear()


def test_preferences_escape(root):
    class MemorySettings:
        def __init__(self):
            self.data = {}

        def value(self, key, default=None, type=None):
            value = self.data.get(key, default)
            if type is bool:
                return bool(value)
            if type is int:
                return int(value)
            return value

        def setValue(self, key, value):
            self.data[key] = value

        def sync(self):
            pass

    class Root:
        def set_grain(self, on):
            pass

    class FakeStudio(QWidget):
        def __init__(self):
            super().__init__()
            self.settings = MemorySettings()
            self.replay_seconds = 300
            self.root = Root()

        def set_replay_seconds(self, value):
            self.replay_seconds = value

        def set_always_on_top(self, on):
            pass

        def refresh(self):
            pass

    original = studio.mic_devices
    studio.mic_devices = lambda: []
    try:
        fake = FakeStudio()
        fake.settings.data["opacity"] = "not-a-number"
        dialog = studio.Settings(fake)
        dialog.show()
        check(dialog.opacity.value() == 95,
              f"corrupt opacity loaded as {dialog.opacity.value()}")
        check(studio.opacity_percent("not-a-number") == 95,
              "a corrupt saved opacity did not fall back")
        check(studio.opacity_percent(0) == 75,
              "a saved opacity below the slider range was not clamped")
        check(studio.opacity_percent(120) == 100,
              "a saved opacity above the slider range was not clamped")
        app.processEvents()
        check(dialog.nav.focusPolicy() != Qt.NoFocus,
              "Preferences rail cannot be reached from the keyboard")
        check(dialog.nav.accessibleName() == "Preferences sections",
              f"Preferences rail name {dialog.nav.accessibleName()!r}")
        check(dialog.nav.accessibleDescription(),
              "Preferences rail has no keyboard hint")
        opens = dialog.findChildren(QPushButton, "setOpen")
        check(len(opens) == 4, f"Storage has {len(opens)} Open buttons")
        check({button.accessibleName() for button in opens} == {
            "Open Screenshots folder", "Open Replay buffer folder",
            "Open Recordings folder", "Open Buffer cache folder"},
              f"ambiguous Open buttons: {[b.accessibleName() for b in opens]!r}")
        for control, name in (
                (dialog.replay, "Replay buffer length"),
                (dialog.bitrate, "Video bitrate"),
                (dialog.mic, "Microphone input"),
                (dialog.opacity, "Panel opacity"),
                (dialog.sort, "Sort order")):
            check(control.accessibleName() == name,
                  f"control name {control.accessibleName()!r} != {name!r}")
            check(control.accessibleDescription(),
                  f"{name} has no accessible description")
        dialog.bitrate.setValue(120)
        dialog.bitrate_timer.stop()
        dialog.save_bitrate()
        check(dialog.bitrate_value.text() == "120 Mbps",
              f"bitrate label {dialog.bitrate_value.text()!r}")
        check(dialog.studio.settings.data.get("video_bitrate") == 120,
              "bitrate slider did not save")
        check("Manual recording" in dialog.bitrate_hint.text(),
              "bitrate estimate missing from Preferences")
        dialog.bitrate.setSliderDown(True)
        dialog.bitrate.setValue(130)
        check(not dialog.bitrate_timer.isActive(),
              "dragging the bitrate slider started the save timer")
        dialog.bitrate.setSliderDown(False)
        dialog.bitrate_timer.stop()
        QTest.keyClick(dialog, Qt.Key_Escape)
        app.processEvents()
        check(not dialog.isVisible(), "Escape did not close Preferences")
        dialog.close()
        dialog.deleteLater()
    finally:
        studio.mic_devices = original


def test_preferences_close_flushes_pending_bitrate(root):
    class MemorySettings:
        def __init__(self):
            self.data = {"video_bitrate": 80}
            self.synced = False

        def value(self, key, default=None, type=None):
            value = self.data.get(key, default)
            if type is bool:
                return bool(value)
            if type is int:
                return int(value)
            return value

        def setValue(self, key, value):
            self.data[key] = value

        def sync(self):
            self.synced = True

    class Root:
        def set_alpha(self, value):
            pass

        def set_grain(self, on):
            pass

    class FakeStudio(QWidget):
        def __init__(self):
            super().__init__()
            self.settings = MemorySettings()
            self.replay_seconds = 300
            self.root = Root()

        def set_replay_seconds(self, value):
            self.replay_seconds = value

        def set_always_on_top(self, on):
            pass

        def refresh(self):
            pass

    original = studio.mic_devices
    studio.mic_devices = lambda: []
    try:
        fake = FakeStudio()
        dialog = studio.Settings(fake)
        try:
            dialog.show()
            dialog.bitrate.setValue(135)
            check(dialog.bitrate_timer.isActive(),
                  "a settled bitrate did not arm the debounce timer")
            dialog.close()
            check(not dialog.bitrate_timer.isActive(),
                  "closing Preferences left the bitrate save pending")
            check(fake.settings.data.get("video_bitrate") == 135,
                  "closing Preferences lost the pending bitrate")
            check(fake.settings.synced,
                  "closing Preferences did not sync the bitrate")
        finally:
            dialog.bitrate_timer.stop()
            dialog.close()
            dialog.deleteLater()
            app.processEvents()
    finally:
        studio.mic_devices = original


def test_clip_date(root):
    now = time.mktime((2026, 12, 5, 18, 0, 0, 0, 0, -1))
    today = time.mktime((2026, 12, 5, 9, 15, 0, 0, 0, -1))
    yesterday = time.mktime((2026, 12, 4, 9, 15, 0, 0, 0, -1))
    last_year = time.mktime((2025, 12, 5, 9, 15, 0, 0, 0, -1))
    check(studio.when_text(today, now) == "09:15",
          f"today {studio.when_text(today, now)!r}")
    check(studio.when_text(yesterday, now) == "4 Dec 09:15",
          f"yesterday {studio.when_text(yesterday, now)!r}")
    check(studio.when_text(last_year, now) == "5 Dec 2025 09:15",
          f"last year {studio.when_text(last_year, now)!r}")


def test_clip_date_out_of_range(root):
    now = time.mktime((2026, 12, 5, 18, 0, 0, 0, 0, -1))
    for stamp in (-1, 1e12, float("inf"), float("nan")):
        try:
            text = studio.when_text(stamp, now)
        except Exception as e:
            raise AssertionError(
                f"a clip with mtime {stamp!r} raised {type(e).__name__}: {e}")
        check(text == "Unknown date",
              f"out-of-range mtime {stamp!r} showed {text!r}")


def test_trim_space_uses_the_focused_button(root):
    clip = root / "space-trim.mkv"
    clip.write_bytes(b"x")
    original_warn = studio.TrimDialog._warn
    original_frame = studio.extract_frame
    studio.TrimDialog._warn = lambda self, message: None
    studio.extract_frame = lambda path, seconds, width: None
    dialog = None
    try:
        dialog = studio.TrimDialog(clip, 10.0)
        dialog.show()
        dialog.activateWindow()
        app.processEvents()
        dialog.add.setFocus(Qt.OtherFocusReason)
        app.processEvents()
        check(QApplication.focusWidget() is dialog.add,
              f"could not focus Add clip: {QApplication.focusWidget()!r}")
        QTest.keyClick(dialog.add, Qt.Key_Space)
        app.processEvents()
        check(len(dialog.segments) == 1,
              "Space did not activate the focused button")
        dialog.timeline.setFocus(Qt.OtherFocusReason)
        app.processEvents()
        check(QApplication.focusWidget() is dialog.timeline,
              f"could not focus the timeline: {QApplication.focusWidget()!r}")
        QTest.keyClick(dialog.timeline, Qt.Key_Space)
        app.processEvents()
        check(dialog.timer.isActive(), "Space did not start playback")
        dialog.timer.stop()
        dialog.player.stop()
    finally:
        studio.TrimDialog._warn = original_warn
        studio.extract_frame = original_frame
        if dialog is not None:
            dialog.close()
            dialog.deleteLater()
            app.processEvents()


def test_trim_mark_at_boundary_keeps_split_undoable(root):
    clip = root / "split-mark.mp4"
    clip.write_bytes(b"x")
    original_warn = studio.TrimDialog._warn
    original_extract = studio.extract_frame
    original_size = studio.video_size
    studio.TrimDialog._warn = lambda self, message: None
    studio.extract_frame = lambda path, seconds, width: None
    studio.video_size = lambda path: (640, 360)
    dialog = None
    try:
        dialog = studio.TrimDialog(clip, 10.0)
        dialog.timeline.set_playhead(5.0)
        dialog.split_here()
        check(dialog.timeline.split_at == 5.0, "split did not start")
        dialog.set_start_here()
        check(dialog.timeline.split_at is None,
              "marking the in point left a stale split active")
        dialog.undo_edit()
        check(dialog.timeline.split_at == 5.0
              and dialog.timeline.keep_side == "right",
              "undo after marking the in point at the split lost the split")
    finally:
        studio.TrimDialog._warn = original_warn
        studio.extract_frame = original_extract
        studio.video_size = original_size
        if dialog is not None:
            dialog.close()
            dialog.deleteLater()
            app.processEvents()


def test_strip_request_avoids_decoding_cache(root):
    folder = root / "strip-request"
    folder.mkdir()
    clip = folder / "clip.mp4"
    clip.write_bytes(b"x")
    studio.THUMB_DIR.mkdir(parents=True, exist_ok=True)
    dest = studio.strip_cache_path(clip)
    sheet = QImage(studio.STRIP_WIDTH * studio.STRIP_FRAMES, 90,
                   QImage.Format_RGB32)
    sheet.fill(0x2a3340)
    check(dest is not None and sheet.save(str(dest)),
          "could not write the strip cache")
    calls = []
    original = (studio.load_image, studio.build_strip)
    studio.load_image = lambda path: calls.append(("load", path))
    studio.build_strip = lambda *a, **k: calls.append(("build", a))
    cache = studio.StripCache()
    try:
        cache.request(clip)
        check(not calls, f"StripCache decoded on request: {calls!r}")
    finally:
        studio.load_image, studio.build_strip = original
        dest.unlink(missing_ok=True)


def test_trim_dialog_outlives_its_row(root):
    with sandboxed_studio(root, "trim-dialog-parent") as win:
        clip = studio.RECORD_DIR / "trim-dialog-parent.mp4"
        studio.RECORD_DIR.mkdir(parents=True, exist_ok=True)
        clip.write_bytes(b"clip")
        win.refresh()
        row = next((win.list.itemAt(i).widget()
                    for i in range(win.list.count())
                    if isinstance(win.list.itemAt(i).widget(), studio.ClipRow)
                    and win.list.itemAt(i).widget().path == clip), None)
        check(row is not None, "the trim test clip has no row")
        made = []

        class FakeTrimDialog(studio.QDialog):
            def __init__(self, path, total, parent=None):
                super().__init__(parent)
                made.append(self)

            def exec(self):
                (studio.RECORD_DIR / "trim-dialog-extra.mp4").write_bytes(b"x")
                win.refresh()
                return 0

        original = studio.TrimDialog
        studio.TrimDialog = FakeTrimDialog
        try:
            row._trim()
        finally:
            studio.TrimDialog = original
        check(len(made) == 1, f"trim dialog count {len(made)}")
        dialog = made[0]
        check(dialog.parent() is win,
              f"trim dialog parent is {type(dialog.parent()).__name__}")
        check(win.findChild(studio.QDialog) is dialog,
              "the trim dialog was parented outside the window")
        check(row not in [win.list.itemAt(i).widget()
                          for i in range(win.list.count())],
              "the refreshed row was not replaced")


def test_trim_dialog_is_released_after_closing(root):
    with sandboxed_studio(root, "trim-dialog-release") as win:
        clip = studio.RECORD_DIR / "trim-dialog-release.mp4"
        studio.RECORD_DIR.mkdir(parents=True, exist_ok=True)
        clip.write_bytes(b"clip")
        win.refresh()
        row = next((win.list.itemAt(i).widget()
                    for i in range(win.list.count())
                    if isinstance(win.list.itemAt(i).widget(), studio.ClipRow)
                    and win.list.itemAt(i).widget().path == clip), None)
        check(row is not None, "the trim release clip has no row")
        made = []

        class FakeTrimDialog(studio.QDialog):
            def __init__(self, path, total, parent=None):
                super().__init__(parent)
                made.append(self)

            def exec(self):
                return 0

        original = studio.TrimDialog
        studio.TrimDialog = FakeTrimDialog
        try:
            row._trim()
        finally:
            studio.TrimDialog = original
        check(len(made) == 1, f"trim dialog count {len(made)}")
        app.processEvents()
        app.sendPostedEvents(made[0], QEvent.DeferredDelete)
        app.processEvents()
        check(not win.findChildren(studio.QDialog),
              "a closed trim dialog stayed parented to the window")


def test_trim_path_skips_part_files(root):
    clip = root / "trim-part.mp4"
    clip.write_bytes(b"x")
    (root / "trim-part_trim.part.mp4").write_bytes(b"x")
    check(studio.trim_path(clip).name == "trim-part_trim_2.mp4",
          "a part file did not reserve its trim name")
    (root / "trim-part_trim_2.mp4").write_bytes(b"x")
    check(studio.trim_path(clip).name == "trim-part_trim_3.mp4",
          "a taken trim name was reused")
    (root / "trim-part_trim_3.part.mp4").write_bytes(b"x")
    check(studio.trim_path(clip).name == "trim-part_trim_4.mp4",
          "a taken part name was reused")


def test_missing_strip_source(root):
    missing = root / "missing-strip.mp4"
    check(studio.strip_cache_path(missing) is None,
          "a missing clip got a strip cache path")
    check(studio.load_strip(missing) == [],
          "a missing clip produced strip frames")
    check(studio.build_strip(missing) is None,
          "a missing clip produced a filmstrip")


def test_missing_clip_mtime(root):
    missing = root / "already-gone.mp4"
    check(studio.file_mtime(missing) == 0.0,
          "a vanished clip should not break the refresh key")
    present = root / "still-here.mp4"
    present.write_bytes(b"")
    check(studio.file_mtime(present) > 0, "a real clip lost its mtime")


def test_duration_failure_is_not_cached(root):
    clip = root / "duration-cache.mp4"
    clip.write_bytes(b"clip")
    replies = [OSError("probe failed"), SimpleNamespace(stdout="nan\n"),
               SimpleNamespace(stdout="12.5\n")]
    calls = []

    def fake_run(args):
        calls.append(args)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    original = studio._run
    studio._run = fake_run
    st = clip.stat()
    key = (str(clip), st.st_mtime, st.st_size)
    studio._durations.pop(key, None)
    try:
        check(_real_duration(clip) == 0.0,
              "a failed probe returned a duration")
        check(_real_duration(clip) == 0.0,
              "an invalid probe returned a duration")
        check(_real_duration(clip) == 12.5,
              "a cached failed probe hid the real duration")
        check(_real_duration(clip) == 12.5,
              "a valid duration was not cached")
        check(len(calls) == 3,
              f"duration probe count was {len(calls)}, want 3")
    finally:
        studio._run = original
        studio._durations.pop(key, None)


def test_explorer_select_args(root):
    path = Path(r"C:\Videos\Captures\clip one, two.mp4")
    args = studio.explorer_select_args(path)
    check(args == ["explorer", "/select,", str(path)],
          f"explorer select args {args!r}")


def test_cover_rect_wide_source(root):
    crop = studio.cover_rect(studio.QSize(4000, 2), 148, 84)
    check(crop.width() == 4 and crop.height() == 2,
          f"wide cover crop is {crop.width()}x{crop.height()}")
    check(crop.x() == 1998 and crop.y() == 0,
          "wide cover crop was not centred")
    check(studio.cover_rect(studio.QSize(0, 0), 148, 84).isNull(),
          "an empty source produced a cover crop")


def test_frame_size_caps(root):
    check(studio.fit_frame_height(760, 1920, 1080) == 428,
          "normal preview height changed")
    check(studio.fit_frame_height(760, 100, 100_000) <= studio.MAX_FRAME_H,
          "a tall aspect ratio was not capped")
    check(studio.fit_frame_height(760, 0, 1080) == 0,
          "a missing source size produced a frame")
    crop = studio.cover_rect(studio.QSize(2, 4000), 148, 84).toRect()
    check(crop.width() <= 2 and crop.height() <= 84,
          f"extreme cover crop is {crop.size()}")

    tall_png = root / "tall.png"
    png = QImage(2, 4000, QImage.Format_RGB32)
    png.fill(0x2a3340)
    check(png.save(str(tall_png)), "could not write the tall PNG")
    png_thumb = _real_thumbnail(tall_png)
    check(png_thumb is not None, "tall PNG got no thumbnail")
    saved = studio.load_image(png_thumb)
    check(saved is not None and saved.width() == studio.THUMB_W * 2
          and saved.height() == studio.THUMB_H * 2,
          "tall PNG thumbnail was not cropped to the row size")
    png_thumb.unlink()

    captured = []

    class Done:
        returncode = 0
        stdout = b""

    original_run = studio.subprocess.run
    original_popen = studio.subprocess.Popen
    studio.subprocess.run = (
        lambda args, **kwargs: captured.append(args) or Done())

    def no_process(*args, **kwargs):
        raise OSError("blocked by the test")

    studio.subprocess.Popen = no_process
    try:
        check(studio.extract_frame(Path("x"), 0, 760) is None,
              "an empty frame decoded")
        vf = captured[0][captured[0].index("-vf") + 1]
        check(f":{studio.MAX_FRAME_H}:" in vf,
              f"frame filter has no height cap: {vf}")

        player = studio._Player(Path("x"), (16, 8192))
        player.start(0)
        check(player._out_size[1] <= studio.MAX_FRAME_H,
              f"player frame is {player._out_size}")
        player.stop()
    finally:
        studio.subprocess.run = original_run
        studio.subprocess.Popen = original_popen


def test_pillow_security_floor(root):
    import PIL
    major = int(PIL.__version__.split(".")[0])
    check(major >= 13,
          f"Pillow {PIL.__version__} is below the security floor (13.0.0)")


def test_trim(root):
    check(studio.format_time(0) == "0:00.000", "zero time format")
    check(studio.format_time(62.5) == "1:02.500", "minute time format")
    check(studio.format_time(3723.5) == "1:02:03.500", "hour time format")
    check(studio.format_time(62.5, False) == "1:02", "clock format")
    check(studio.format_ruler(0) == "00:00:00", "ruler zero format")
    check(studio.format_ruler(3723) == "01:02:03", "ruler hour format")

    timeline = studio.TrimTimeline(120.0)
    timeline.resize(1000, 132)
    video, audio = timeline.track_rects()
    check(video.height() == 96 and audio.height() == 34,
          f"track heights {video.height()} {audio.height()}")
    check(audio.top() > video.bottom(), "audio lane overlaps the video lane")
    check(timeline.time_at(0) == 0.0 and timeline.time_at(999) == 120.0,
          "timeline does not span the clip")
    check(abs(timeline.x_at(60.0) - 499.5) < 0.01, "timeline x mapping")
    check(timeline.time_at(-50) == 0.0 and timeline.time_at(2000) == 120.0,
          "timeline scrub not clamped")
    timeline.set_range(90.0, 30.0)
    check(timeline.start == 90.0 and timeline.end == 90.0,
          "a backwards range was not ordered")
    timeline.set_range(-10.0, 500.0)
    check(timeline.start == 0.0 and timeline.end == 120.0,
          "a range outside the clip was not clamped")
    check(timeline.set_split(30.0), "split at the playhead was rejected")
    check(timeline.split_at == 30.0 and timeline.start == 30.0
          and timeline.end == 120.0, "split did not keep the right part")
    QTest.mouseClick(timeline, Qt.LeftButton,
                     pos=QPoint(round(timeline.x_at(15.0)), 80))
    check(timeline.keep_side == "left" and timeline.start == 0.0
          and timeline.end == 30.0,
          "clicking the dimmed part did not keep it")
    timeline.keep("right")
    check(timeline.start == 30.0 and timeline.end == 120.0,
          "split did not switch back to the right part")
    timeline.clear_split()
    check(timeline.split_at is None and timeline.start == 0.0
          and timeline.end == 120.0, "unsplit did not restore the range")
    check(not timeline.set_split(0.0), "split at the edge was allowed")

    # Filmora-style edge trim: drag the edge in, then back out to restore.
    QTest.mousePress(timeline, Qt.LeftButton, pos=QPoint(0, 80))
    QTest.mouseMove(timeline, QPoint(round(timeline.x_at(12.0)), 80))
    QTest.mouseRelease(timeline, Qt.LeftButton,
                       pos=QPoint(round(timeline.x_at(12.0)), 80))
    check(abs(timeline.start - 12.0) < 0.2,
          f"left edge trim landed at {timeline.start}")
    check(timeline.playhead == timeline.start,
          "the preview did not follow the trimmed edge")
    QTest.mousePress(timeline, Qt.LeftButton,
                     pos=QPoint(round(timeline.x_at(timeline.start)), 80))
    QTest.mouseMove(timeline, QPoint(0, 80))
    QTest.mouseRelease(timeline, Qt.LeftButton, pos=QPoint(0, 80))
    check(timeline.start == 0.0, "the edge did not drag back out")
    QTest.mousePress(timeline, Qt.LeftButton,
                     pos=QPoint(round(timeline.x_at(timeline.end)), 80))
    QTest.mouseMove(timeline, QPoint(round(timeline.x_at(100.0)), 80))
    QTest.mouseRelease(timeline, Qt.LeftButton,
                       pos=QPoint(round(timeline.x_at(100.0)), 80))
    check(abs(timeline.end - 100.0) < 0.2,
          f"right edge trim landed at {timeline.end}")
    check(timeline.playhead == timeline.end,
          "the preview did not follow the out point")
    timeline.set_range(0.0, 120.0)

    # Hovering an edge shows the trim cursor and the edge time.
    for x, want, cursor in ((2, "start", Qt.SizeHorCursor),
                            (500, None, Qt.PointingHandCursor)):
        QApplication.sendEvent(
            timeline, QMouseEvent(QEvent.MouseMove, QPointF(x, 80),
                                  QPointF(x, 80), Qt.NoButton, Qt.NoButton,
                                  Qt.NoModifier))
        check(timeline._hover == want, f"hover edge {timeline._hover!r}")
        check(timeline.cursor().shape() == cursor,
              f"hover cursor {timeline.cursor().shape()}")

    # Filmora-style zoom: the slider narrows the view but keeps the mapping.
    timeline.set_range(10.0, 30.0)
    timeline.set_playhead(15.0)
    fit_pps = timeline.pps()
    timeline.set_zoom(0.3)
    check(timeline.pps() > fit_pps, "zoom did not magnify the timeline")
    check(timeline.view_span() < 120.0, "zoom did not narrow the view")
    check(abs(timeline.time_at(timeline.x_at(15.0)) - 15.0) < 0.01,
          "zoomed timeline lost its time mapping")
    timeline.set_zoom(1.0)
    check(timeline.view_span() < 3.0,
          f"max zoom shows {timeline.view_span()} s")
    timeline.set_zoom(0.0)
    check(abs(timeline.view_span() - 120.0) < 0.01,
          "fit did not show the whole clip")

    # At a moderate zoom the start edge is visible and still lands exactly.
    timeline.set_range(10.0, 30.0)
    timeline.set_playhead(15.0)
    timeline.set_zoom(0.25)
    x0 = round(timeline.x_at(10.0))
    x1 = round(timeline.x_at(11.0))
    check(x0 > 0, "the start edge was off-screen at the test zoom")
    QTest.mousePress(timeline, Qt.LeftButton, pos=QPoint(x0, 80))
    QTest.mouseMove(timeline, QPoint(x1, 80))
    QTest.mouseRelease(timeline, Qt.LeftButton, pos=QPoint(x1, 80))
    check(abs(timeline.start - 11.0) < 0.15,
          f"zoomed edge trim landed at {timeline.start}")
    timeline.set_zoom(0.0)
    timeline.set_range(0.0, 120.0)

    timeline._drag = "start"
    lines = timeline._tooltip_lines()
    timeline._drag = None
    check(lines[0].startswith("Start") and "0:00.000" in lines[0],
          f"start tooltip {lines!r}")
    check(lines[1].startswith("Length") and "2:00.000" in lines[1],
          f"length tooltip {lines!r}")

    # Clicking the ruler scrubs without touching the trim.
    QTest.mousePress(timeline, Qt.LeftButton,
                     pos=QPoint(round(timeline.x_at(20.0)), 10))
    QTest.mouseMove(timeline, QPoint(round(timeline.x_at(25.0)), 10))
    QTest.mouseRelease(timeline, Qt.LeftButton,
                       pos=QPoint(round(timeline.x_at(25.0)), 10))
    check(abs(timeline.playhead - 25.0) < 0.2,
          f"ruler scrub landed at {timeline.playhead}")
    check(timeline.start == 0.0 and timeline.end == 120.0,
          "ruler scrub changed the trim")

    # The Filmora look: the clip is painted only inside the kept range, the
    # audio lane is blue, and the playhead is orange.
    timeline.resize(400, 190)
    timeline.set_range(10.0, 20.0)
    timeline.set_playhead(15.0)
    timeline.set_zoom(0.0)
    frame = QImage(40, 24, QImage.Format_RGB32)
    frame.fill(0x336699)
    timeline.set_frames([frame] * studio.STRIP_FRAMES)
    video, audio = timeline.track_rects()
    shot = timeline.grab().toImage()
    inside = shot.pixelColor(round(timeline.x_at(12.5)),
                             round(video.center().y()))
    check(inside.blue() > inside.red() + 20,
          f"video clip missing inside range: {inside.name()}")
    outside = shot.pixelColor(round(timeline.x_at(30.0)),
                              round(video.center().y()))
    check(max(outside.red(), outside.green(), outside.blue()) < 70,
          f"video clip painted outside range: {outside.name()}")
    audio_in = shot.pixelColor(round(timeline.x_at(12.5)),
                               round(audio.center().y()))
    check(audio_in.blue() > audio_in.red() + 20,
          f"audio lane missing inside range: {audio_in.name()}")
    audio_out = shot.pixelColor(round(timeline.x_at(30.0)),
                                round(audio.center().y()))
    check(max(audio_out.red(), audio_out.green(), audio_out.blue()) < 70,
          f"audio lane painted outside range: {audio_out.name()}")
    playhead = shot.pixelColor(round(timeline.x_at(15.0)), 3)
    check(playhead.red() > 180 and playhead.green() < 150,
          f"playhead not orange: {playhead.name()}")

    seek = studio.SeekBar(120.0)
    seek.resize(400, 24)
    hits = []
    seek.seeked.connect(hits.append)
    QTest.mouseClick(seek, Qt.LeftButton, pos=QPoint(200, 12))
    check(hits and abs(hits[-1] - 60.0) < 2.0,
          f"seek bar gave {hits[-1] if hits else None}")
    seek.set_value(30.0)
    seek.set_range(10.0, 20.0)
    check(abs(seek.value - 30.0) < 0.01
          and seek.start == 10.0 and seek.end == 20.0,
          "seek bar state did not stick")

    args = studio.trim_args(Path("in.mkv"), 10.0, 20.5, Path("out.mp4"),
                            "hevc", "hevc_nvenc", 70)
    check(args[args.index("-ss") + 1] == "10.000", f"start args {args!r}")
    check(args[args.index("-t") + 1] == "10.500", f"length args {args!r}")
    # A stream copy can only start on a keyframe; VLC then shows the pre-roll.
    check("copy" not in args,
          "trim still stream-copies instead of cutting exactly")
    check(args[args.index("-c:v") + 1] == "hevc_nvenc",
          f"trim video encoder {args!r}")
    check(args[args.index("-c:a") + 1] == "aac",
          f"trim audio encoder {args!r}")
    check(args[args.index("-fps_mode") + 1] == "cfr",
          f"trim must resample to the frame grid, not bunch frames: {args!r}")
    check("hvc1" in args, "HEVC trim lost the QuickTime tag")
    check(args.index("-protocol_whitelist") < args.index("-i"),
          "trim did not restrict the input protocols before opening it")
    check("-t" not in studio.trim_args(
              Path("in.mp4"), 5.0, None, Path("out.mp4")),
          "open-ended trim got a length")

    h264 = studio.trim_args(Path("in.mp4"), 0, 5, Path("out.mp4"), "h264")
    check("libx264" in h264, "an h264 trim was not re-encoded as h264")
    check("hvc1" not in h264, "h264 clip tagged as HEVC")

    clip = root / "clip.mkv"
    clip.write_bytes(b"x")
    check(studio.video_size(clip) == (0, 0),
          "a broken clip reported a video size")
    first = studio.trim_path(clip)
    check(first.name == "clip_trim.mp4", f"trim name {first.name!r}")
    first.write_bytes(b"x")
    check(studio.trim_path(clip).name == "clip_trim_2.mp4",
          "a second trim would overwrite the first")

    original_warn = studio.TrimDialog._warn
    original_frame = studio.extract_frame
    studio.TrimDialog._warn = lambda self, message: None
    studio.extract_frame = lambda path, seconds, width: None
    try:
        dialog = studio.TrimDialog(clip, 120.0)
        hint = dialog.hint.toolTip()
        check("re-encoded" in hint and "keyframe" not in hint,
              f"trim hint still describes a stream copy: {hint!r}")
        dialog.timeline.set_range(60.0, 30.0)
        dialog.accept()
        check(dialog.result() != studio.QDialog.Accepted,
              "an empty range was accepted")
        dialog.timeline.set_playhead(42.0)
        dialog.set_start_here()
        dialog.timeline.set_playhead(84.0)
        dialog.set_end_here()
        check(dialog.timeline.start == 42.0 and dialog.timeline.end == 84.0,
              "set start/end here did not use the playhead")
        check(dialog.in_pill.text() == "IN  0:42.000"
              and dialog.out_pill.text() == "OUT 1:24.000",
              f"range pills {dialog.in_pill.text()!r} "
              f"{dialog.out_pill.text()!r}")
        check(dialog.selected.text() == "LENGTH 42.0 s",
              f"length pill {dialog.selected.text()!r}")
        dialog.timeline.set_range(10.0, 20.0)
        dialog.timeline.set_playhead(25.0)
        check(dialog._play_from() == 10.0,
              "play did not jump to the in point")
        dialog.timeline.set_playhead(15.0)
        check(dialog._play_from() == 15.0,
              "play moved a playhead inside the range")
        dialog.timeline.set_playhead(19.9)
        dialog._last_tick = time.monotonic() - 1.0
        dialog._tick()
        check(dialog.timeline.playhead == 20.0,
              "playback ran past the out point")
        dialog.timeline.set_range(42.0, 84.0)
        dialog.accept()
        check(dialog.result() == studio.QDialog.Accepted,
              "a valid range was rejected")
        check(dialog.start_seconds == 42.0 and dialog.end_seconds == 84.0,
              "the picked range kept the wrong values")
        dialog.close()

        # Add clip queues several ranges from one source for one export.
        batch = studio.TrimDialog(clip, 120.0)
        for start, end in ((10.0, 20.0), (30.0, 40.0)):
            batch.timeline.set_range(start, end)
            batch.add_range()
        check(len(batch.segments) == 2, "Add clip did not queue two ranges")
        check(not batch.clear_batch.isHidden(),
              "the queued clips have no clear control")
        batch.timeline.set_range(30.0, 40.0)
        check(batch.trim.text() == "Trim 2 clips",
              f"queued trim button {batch.trim.text()!r}")
        batch.timeline.set_range(50.0, 60.0)
        batch._refresh_batch()
        check(batch.trim.text() == "Trim 3 clips",
              "the current range was not counted with the queue")
        batch.accept()
        check(batch.ranges == [(10.0, 20.0), (30.0, 40.0), (50.0, 60.0)],
              f"queued ranges {batch.ranges!r}")
        batch.close()

        # A failed range must not stop the rest or reuse a saved name.
        calls = []

        def fake_trim(src, start, end, out):
            calls.append(start)
            if start == 30.0:
                return None
            out.write_bytes(b"x")
            return out

        original_trim = studio.trim_clip
        studio.trim_clip = fake_trim
        try:
            saved = studio.trim_clip_ranges(
                clip, [(10.0, 20.0), (30.0, 40.0), (50.0, 60.0)])
        finally:
            studio.trim_clip = original_trim
        check(calls == [10.0, 30.0, 50.0],
              f"not every queued range was exported: {calls}")
        check(len(saved) == 2 and saved[0] != saved[1]
              and all(p.exists() for p in saved),
              f"trim outputs {[p.name for p in saved]}")

        split = studio.TrimDialog(clip, 120.0)
        split.show()
        app.processEvents()
        check(split.windowTitle().endswith("clip.mkv"),
              f"trim title {split.windowTitle()!r}")
        for control, name in (
                (split.play, "Play or pause the selected range"),
                (split.undo, "Undo trim edit"),
                (split.redo, "Redo trim edit"),
                (split.delete_btn, "Delete the dimmed side"),
                (split.zoom_out, "Zoom out"),
                (split.zoom, "Timeline zoom"),
                (split.zoom_in, "Zoom in"),
                (split.fit, "Fit the whole clip"),
                (split.seek, "Preview position"),
                (split.timeline, "Trim timeline")):
            check(control.accessibleName() == name,
                  f"trim control name {control.accessibleName()!r} != {name!r}")
        check(not split.delete_btn.isEnabled(),
              "Delete was enabled without a split")
        split.timeline.set_playhead(30.0)
        split.split_here()
        check(split.delete_btn.isEnabled(),
              "Delete stayed disabled after a split")
        check(split.timeline.split_at == 30.0, "dialog split point missing")
        check(split.timeline.start == 30.0 and split.timeline.end == 120.0,
              "dialog split did not keep the right part")
        check(split.split.text() == "Unsplit", "split button did not change")
        check("right part is kept" in split.hint.text(),
              "split hint did not update")
        split.timeline.keep("left")
        check(split.timeline.start == 0.0 and split.timeline.end == 30.0,
              "dialog split did not switch sides")
        check(split.timeline.playhead == 0.0,
              "split preview did not jump to the kept part")
        check(split.in_pill.text() == "IN  0:00.000",
              "start pill not synced after split")
        check(split.out_pill.text() == "OUT 0:30.000",
              "end pill not synced after split")
        split.timeline.set_playhead(12.5)
        split._update_clock()
        check(split.seek.value == 12.5,
              f"seek bar did not follow the playhead: {split.seek.value}")
        check(split.clock.text() == "0:12.500 / 2:00.000",
              f"clock text {split.clock.text()!r}")
        split.zoom.setValue(500)
        check(abs(split.timeline.zoom() - 0.5) < 0.001,
              "zoom slider did not reach the timeline")
        split.fit.click()
        check(split.timeline.zoom() == 0.0, "Fit did not reset the zoom")

        # Dragging an edge near the viewport margin must not scroll it away.
        split.timeline.set_range(2.0, 118.8)
        split.timeline.set_playhead(118.5)
        split.zoom.setValue(300)
        x0 = round(split.timeline.x_at(118.8))
        x1 = round(split.timeline.x_at(118.5))
        x2 = round(split.timeline.x_at(118.0))
        expected = split.timeline.time_at(x2)
        check(x0 > split.timeline.width() * 0.8,
              f"margin test edge at {x0}")
        QTest.mousePress(split.timeline, Qt.LeftButton, pos=QPoint(x0, 90))
        QTest.mouseMove(split.timeline, QPoint(x1, 90))
        QTest.mouseMove(split.timeline, QPoint(x2, 90))
        QTest.mouseRelease(split.timeline, Qt.LeftButton, pos=QPoint(x2, 90))
        check(abs(split.timeline.end - expected) < 0.1,
              f"edge near the margin landed at {split.timeline.end}, "
              f"wanted {expected}")
        split.fit.click()
        split.timeline.set_range(0.0, 120.0)

        # A trim can be undone and redone like the video shows.
        split.timeline.set_range(0.0, 120.0)
        split.timeline.set_playhead(60.0)
        split.set_start_here()
        check(split.timeline.start == 60.0, "start mark was not applied")
        split.undo_edit()
        check(split.timeline.start == 0.0, "undo did not restore the start")
        split.redo_edit()
        check(split.timeline.start == 60.0, "redo did not reapply the start")
        split.undo_edit()

        # Split, then Delete drops the dimmed side; undo brings it back.
        split.timeline.set_range(0.0, 120.0)
        split.timeline.set_playhead(30.0)
        split.split_here()
        check(split.timeline.split_at == 30.0, "dialog split for delete failed")
        split._delete_side()
        check(split.timeline.split_at is None
              and split.timeline.start == 30.0
              and split.timeline.end == 120.0,
              "Delete did not commit the kept side")
        check(not split.delete_btn.isEnabled(),
              "Delete stayed enabled after committing the side")
        split.undo_edit()
        check(split.timeline.split_at == 30.0
              and split.timeline.start == 30.0,
              "undo did not restore the split")
        split.redo_edit()
        check(split.timeline.split_at is None, "redo did not redo the delete")

        split.timeline.set_range(0.0, 120.0)
        split.timeline.set_playhead(30.0)
        split.split_here()
        split.timeline.clear_split()
        check(split.timeline.split_at is None
              and split.timeline.start == 0.0
              and split.timeline.end == 120.0,
              "dialog unsplit did not restore the range")
        check(split.split.text() == "Split", "split button did not reset")
        split.timeline.set_playhead(30.0)
        split.split_here()
        split.accept()
        check(split.start_seconds == 30.0 and split.end_seconds == 120.0,
              "the split range was not saved")
        split.close()
    finally:
        studio.TrimDialog._warn = original_warn
        studio.extract_frame = original_frame


def test_trim_survives_part_stat_race(root):
    src = root / "trim-stat-source.mp4"
    src.write_bytes(b"x")
    out = root / "trim-stat_trim.mp4"
    real_part = out.with_name(out.stem + ".part.mp4")

    class VanishedPart:
        def __str__(self):
            return str(real_part)

        def with_name(self, name):
            return real_part.with_name(name)

        def exists(self):
            return True

        def stat(self):
            raise OSError("part vanished")

        def unlink(self, missing_ok=False):
            pass

    class FakeOut:
        stem = out.stem

        def with_name(self, name):
            return VanishedPart()

        def __str__(self):
            return str(out)

    def run(args, **kwargs):
        if "-show_entries" in args:
            return SimpleNamespace(returncode=0, stdout="")
        return SimpleNamespace(returncode=0)

    original = studio.subprocess.run
    studio.subprocess.run = run
    try:
        try:
            got = studio.trim_clip(src, 0.0, 1.0, FakeOut())
        except OSError as e:
            raise AssertionError(
                f"a trim crashed when its part vanished: {e!r}")
    finally:
        studio.subprocess.run = original
    check(got is None, f"a vanished trim part was reported as saved: {got!r}")
    check(not real_part.exists(), "a vanished trim left a part file behind")


def test_trim_failure_cleans_part(root):
    src = root / "trim-source.mp4"
    src.write_bytes(b"x")
    out = root / "trim-source_trim.mp4"
    part = out.with_name(out.stem + ".part.mp4")
    part.write_bytes(b"partial")

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("ffmpeg", 1)

    original = studio.subprocess.run
    studio.subprocess.run = timeout
    try:
        check(studio.trim_clip(src, 0.0, 1.0, out) is None,
              "a timed-out trim reported success")
    finally:
        studio.subprocess.run = original
    check(not part.exists(), "a timed-out trim left its part file behind")
    check(not out.exists(), "a timed-out trim published a clip")


def test_trim_rename_failure_keeps_output(root):
    src = root / "trim-rename.mp4"
    src.write_bytes(b"x")
    out = root / "trim-rename_trim.mp4"
    alt = root / "trim-rename_trim_2.mp4"
    part = out.with_name(out.stem + ".part.mp4")

    def run(args, **kwargs):
        if "-show_entries" in args:
            return SimpleNamespace(returncode=0, stdout="")
        part.write_bytes(b"trimmed")
        return SimpleNamespace(returncode=0)

    real_replace = os.replace

    def replace(src_path, dst_path):
        if Path(dst_path) == out:
            raise OSError("locked")
        real_replace(src_path, dst_path)

    original = (studio.subprocess.run, studio.os)
    studio.subprocess.run = run
    studio.os = SimpleNamespace(replace=replace)
    try:
        got = studio.trim_clip(src, 0.0, 1.0, out)
    finally:
        studio.subprocess.run, studio.os = original
    check(got == alt and alt.exists() and alt.read_bytes() == b"trimmed",
          f"a failed trim rename lost the finished clip: {got}")
    check(not out.exists(), "a trim whose rename failed was published anyway")
    check(not part.exists(), "the finished trim was left as a part file")


def test_strip_cache(root):
    folder = root / "strip"
    folder.mkdir()
    clip = folder / "strip.mp4"
    clip.write_bytes(b"x")
    studio.THUMB_DIR.mkdir(parents=True, exist_ok=True)
    sheet = QImage(studio.STRIP_WIDTH * studio.STRIP_FRAMES, 90,
                   QImage.Format_RGB32)
    sheet.fill(0x2a3340)
    dest = studio.strip_cache_path(clip)
    check(dest is not None, "no strip cache path")
    check(sheet.save(str(dest)), "could not write the strip cache")
    try:
        frames = studio.load_strip(clip)
        check(len(frames) == studio.STRIP_FRAMES,
              f"strip cache gave {len(frames)} frames")
        check(frames[0].width() == studio.STRIP_WIDTH, "strip frame width")
        check(frames[0].height() == 90, "strip frame height")
    finally:
        dest.unlink(missing_ok=True)

    original_extract = studio.extract_frame
    studio.extract_frame = lambda path, seconds, width: seconds
    try:
        check(studio.extract_frames(Path("x"), [3.0, 1.0, 2.0], 10)
              == [3.0, 1.0, 2.0], "parallel frame order changed")
    finally:
        studio.extract_frame = original_extract

    built = folder / "built.mp4"
    built.write_bytes(b"x")
    built_dest = studio.strip_cache_path(built)
    if built_dest is not None:
        built_dest.unlink(missing_ok=True)
    original_duration = studio.duration
    original_size = studio.video_size
    original_extract = studio.extract_frame
    studio.duration = lambda path: 10.0
    studio.video_size = lambda path: (1920, 1080)
    studio.extract_frame = lambda path, seconds, width: QImage(
        width, max(2, round(width * 9 / 16)), QImage.Format_RGB32)
    try:
        check(studio.build_strip(built) == built_dest,
              "filmstrip was not cached")
        frames = studio.load_strip(built)
        check(len(frames) == studio.STRIP_FRAMES,
              "built filmstrip has the wrong frame count")
        calls = []
        studio.extract_frame = lambda *args: calls.append(args)
        check(studio.build_strip(built) == built_dest,
              "cached filmstrip was not reused")
        check(not calls, "cached filmstrip was rebuilt")
    finally:
        studio.duration = original_duration
        studio.video_size = original_size
        studio.extract_frame = original_extract
        if built_dest is not None:
            built_dest.unlink(missing_ok=True)

    calls = []

    class Cache:
        def request(self, path):
            calls.append(path)

    cache = Cache()
    original = studio.strip_cache
    studio.strip_cache = lambda: cache
    row = None
    try:
        row = row_for(clip)
        check(calls == [clip], f"clip row preload calls {calls!r}")
        row.close()
        row.deleteLater()
        app.processEvents()
        calls.clear()
        make_png(folder / "shot.png")
        row = row_for(folder / "shot.png")
        check(not calls, "screenshot row asked for a filmstrip")
    finally:
        studio.strip_cache = original
        if row is not None:
            row.close()
            row.deleteLater()
            app.processEvents()


def test_video_args(root):
    import recorder
    for name in recorder.ENCODERS:
        args = recorder._video_args(120, name)
        check(args[args.index("-c:v") + 1] == name,
              f"{name} args {args!r}")
        check(args[args.index("-b:v") + 1] == "120M",
              f"{name} bitrate args {args!r}")
        check(args[args.index("-maxrate") + 1] == "165M",
              f"{name} maxrate args {args!r}")
        check(args[args.index("-bufsize") + 1] == "330M",
              f"{name} bufsize args {args!r}")
    check("p010le" in recorder._video_args(120, "hevc_amf"),
          "AMF fallback is not 10-bit")
    check("p010le" in recorder._video_args(120, "hevc_qsv"),
          "QSV fallback is not 10-bit")
    check("yuv420p10le" in recorder._video_args(120, "libx265"),
          "software fallback is not 10-bit")


def test_encoder_fallback(root):
    import recorder
    original_works = recorder._encoder_works
    original_cache = recorder._encoder_cache
    original_log, original_notify = recorder._log, recorder._notify
    recorder._log = lambda text: None
    recorder._notify = lambda text: None
    try:
        recorder._encoder_cache = None
        recorder._encoder_works = lambda name: name == "hevc_qsv"
        check(recorder._encoder() == "hevc_qsv",
              "fallback did not pick the first working encoder")
        recorder._encoder_cache = None
        recorder._encoder_works = lambda name: True
        check(recorder._encoder() == "hevc_nvenc",
              "fallback did not prefer NVENC")
        recorder._encoder_cache = None
        recorder._encoder_works = lambda name: name == "libx265"
        check(recorder._encoder() == "libx265",
              "fallback did not reach software HEVC")
    finally:
        recorder._encoder_works = original_works
        recorder._encoder_cache = original_cache
        recorder._log, recorder._notify = original_log, original_notify


def test_capture_downloads_before_nvenc(root):
    import recorder
    for name in recorder.ENCODERS:
        check(any("hwdownload,format=bgra" in part
                  for part in recorder._capture_filter(name)),
              f"{name} still feeds ddagrab's D3D11 frames to the encoder")
    nvenc = recorder._video_args(80, "hevc_nvenc")
    check(nvenc[nvenc.index("-pix_fmt") + 1] == "bgra",
          "NVENC still round-trips frames through CPU p010le conversion")
    check(nvenc[nvenc.index("-profile:v") + 1] == "main10"
          and nvenc[nvenc.index("-highbitdepth") + 1] == "1",
          f"NVENC RGB capture path lost 10-bit HEVC: {nvenc!r}")
    check(any("setparams=range=limited:colorspace=bt709" in part
              for part in recorder._capture_filter("hevc_nvenc")),
          "NVENC RGB frames would be tagged full-range GBR")
    check(not any("setparams" in part
                  for part in recorder._capture_filter("hevc_amf")),
          "non-NVENC capture filter changed")
    logged = []
    original = recorder._log
    recorder._log = logged.append
    try:
        path = root / "ffmpeg-tail.log"
        path.write_bytes(b"x" * 5000 + b"\nlast ffmpeg error line\n")
        recorder._log_ffmpeg_tail(path, "buffer")
    finally:
        recorder._log = original
    check(logged and "last ffmpeg error line" in logged[0]
          and len(logged[0]) < 2000,
          f"ffmpeg stderr tail not bounded/logged: {logged!r}")


def test_capture_fps(root):
    import recorder
    original = recorder._display_hz
    try:
        recorder._display_hz = lambda: 240
        check(recorder._capture_fps("hevc_nvenc") == recorder.RECORD_FPS,
              "capture fps was not capped to RECORD_FPS")
        recorder._display_hz = lambda: 60
        check(recorder._capture_fps("hevc_nvenc") == 60,
              "a 60 Hz display was raised above its rate")
        recorder._display_hz = lambda: 30
        check(recorder._capture_fps("hevc_nvenc") == 30,
              "a 30 Hz display was raised above its rate")
        recorder._display_hz = lambda: 0
        check(recorder._capture_fps("hevc_nvenc") == recorder.RECORD_FPS,
              "unknown refresh rate lost the fallback")
        recorder._display_hz = lambda: 240
        check(recorder._capture_fps("libx265") == recorder.SOFTWARE_FPS,
              "software HEVC ignored its lower cap")
    finally:
        recorder._display_hz = original


def test_keyframe_args(root):
    import recorder
    nvenc = recorder._keyframe_args(240, 2, "hevc_nvenc")
    check("-forced-idr" in nvenc, "NVENC lost forced IDR")
    qsv = recorder._keyframe_args(240, 2, "hevc_qsv")
    check("-forced_idr" in qsv, "QSV lost forced IDR")
    software = recorder._keyframe_args(240, 2, "libx265")
    check("-forced-idr" not in software and "-forced_idr" not in software,
          "software encoder got an unsupported IDR flag")
    check(software[software.index("-g") + 1] == "480",
          f"keyframe interval {software!r}")


def test_closed_segments(root):
    import recorder
    original = recorder.BUFFER_DIR
    recorder.BUFFER_DIR = root / "segs"
    recorder.BUFFER_DIR.mkdir()
    try:
        (recorder.BUFFER_DIR / "buf_1.mkv").write_bytes(b"x")
        (recorder.BUFFER_DIR / "buf_2.mkv").write_bytes(b"")
        (recorder.BUFFER_DIR / "buf_3.mkv").write_bytes(b"x")
        got = [p.name for p in recorder._closed_segments()]
        check(got == ["buf_1.mkv", "buf_3.mkv"],
              f"empty restart segment kept for concat: {got!r}")
    finally:
        recorder.BUFFER_DIR = original


def test_probe_duration_rejects_invalid(root):
    import recorder
    original = recorder.subprocess.run
    try:
        for text in ("inf", "-inf", "nan", "-3.5", "", "oops"):
            recorder.subprocess.run = (
                lambda *a, _text=text, **k: SimpleNamespace(stdout=_text))
            got = recorder._probe_duration(root / "clip.mkv")
            check(got == 0.0, f"probe accepted {text!r} as {got!r}")
        recorder.subprocess.run = (
            lambda *a, **k: SimpleNamespace(stdout="12.5\n"))
        check(recorder._probe_duration(root / "clip.mkv") == 12.5,
              "probe rejected a valid duration")
    finally:
        recorder.subprocess.run = original


def test_segment_durations(root):
    import recorder
    folder = root / "durs"
    folder.mkdir()
    first = folder / "buf_1000_000000.mkv"
    short = folder / "buf_1000_000001.mkv"
    restarted = folder / "buf_2000_000000.mkv"
    last = folder / "buf_2000_000001.mkv"
    for p in (first, short, restarted, last):
        p.write_bytes(b"x")
    probed = []
    original = recorder._probe_duration
    recorder._probe_duration = lambda p: probed.append(p.name) or {
        short.name: 0.5, last.name: 2.0}[p.name]
    try:
        chosen = [first, short, restarted, last]
        durations = recorder._segment_durations(chosen)
        check(durations == [2.0, 0.5, 2.0, 2.0],
              f"short restart segment mis-counted: {durations!r}")
        check(probed == [short.name, last.name],
              f"probed segments inside one run: {probed!r}")
        listfile = folder / "list.txt"
        recorder._concat_lines(chosen, listfile, durations)
        text = listfile.read_text(encoding="utf-8")
        check("duration 0.500000" in text,
              f"concat list kept the 2 s guess: {text!r}")
        check(text.count("duration 2.000000") == 3,
              f"concat list durations wrong: {text!r}")
        recorder._concat_lines(chosen, listfile)
        check("duration 0.500000" in listfile.read_text(encoding="utf-8"),
              "default concat list ignored the measured duration")
        recorder._probe_duration = lambda p: 0.0
        check(recorder._segment_durations([last]) == [2.0],
              "unreadable segment lost the SEGMENT_SECONDS fallback")
    finally:
        recorder._probe_duration = original


def test_audio_args(root):
    import recorder
    check(recorder._audio_args(None, None) == ([], []),
          "no audio tracks should add no inputs")
    inputs, maps = recorder._audio_args("a.wav", None)
    check(inputs == ["-i", "a.wav"]
          and maps == ["-map", "0:v", "-map", "1:a"],
          f"loopback args {inputs!r} {maps!r}")
    inputs, maps = recorder._audio_args(None, "m.wav")
    check(inputs == ["-i", "m.wav"]
          and maps == ["-map", "0:v", "-map", "1:a"],
          f"mic-only args {inputs!r} {maps!r}")
    inputs, maps = recorder._audio_args("a.wav", "m.wav")
    check(inputs == ["-i", "a.wav", "-i", "m.wav"], f"mix inputs {inputs!r}")
    check(any("amix=inputs=2" in arg for arg in maps), f"mix maps {maps!r}")
    check("[a]" in maps and "0:v" in maps, f"mix output map {maps!r}")


def test_pcm_tail(root):
    import recorder
    original = recorder.BUFFER_DIR
    recorder.BUFFER_DIR = root
    try:
        rate, channels, seconds = 48000, 2, 1
        samples = b"\x01\x00" * channels * rate * 2  # 2 s of non-silence
        (root / "mic_1.pcm").write_bytes(samples)
        wav = recorder._pcm_tail("mic_*.pcm", rate, channels, seconds,
                                 time.time(), 0.0)
        with wave.open(str(wav), "rb") as w:
            frames = w.getnframes()
            data = w.readframes(frames)
        check(frames == rate * seconds,
              f"tail frames {frames} != {rate * seconds}")
        check(data == samples[-len(data):], "tail kept the newest samples")
    finally:
        recorder.BUFFER_DIR = original


def test_loopback_follows_current_endpoint(root):
    import recorder

    class FakePa:
        def get_host_api_info_by_type(self, _):
            return {"defaultOutputDevice": 8}

        def get_device_info_by_index(self, _):
            return {"name": "Headphones (JBL Tune 720BT)",
                    "isLoopbackDevice": False}

        def get_loopback_device_info_generator(self):
            yield {"name": "Headphones (JBL Tune 720BT) [Loopback]",
                   "index": 11}
            yield {"name": "Speakers (Realtek(R) Audio) [Loopback]",
                   "index": 10}

    dev = recorder._loopback_device(FakePa(), "Speakers (Realtek(R) Audio)")
    check(dev["index"] == 10,
          "a stale PortAudio default output picked the old loopback")
    dev = recorder._loopback_device(FakePa())
    check(dev["index"] == 11, "the default loopback fallback broke")


def test_buffer_audio_reopens_a_silent_stream(root):
    import recorder
    original = (recorder._audio_state, recorder._buf_audio_stop,
                recorder._buf_audio_open, recorder._buf_audio_close,
                recorder._default_output_info, recorder._log,
                recorder._buf_audio_fh, recorder.AUDIO_WATCH_SECONDS,
                recorder.AUDIO_STALL_TICKS, recorder.AUDIO_REOPEN_SECONDS)
    st = {"pa": None, "stream": None, "dev": None, "rate": 48000,
          "ch": 2, "t0": 0.0, "frames": 0, "cb_bytes": 0}
    stop = threading.Event()
    calls = {"open": 0}
    endpoint = {"name": "Speakers (Realtek(R) Audio)", "peak": 0.5}
    logs = []

    def fake_open():
        calls["open"] += 1
        st["stream"] = object()
        st["dev"] = {"name": "Speakers (Realtek(R) Audio) [Loopback]"}
        return st["dev"]

    def fake_close():
        st["stream"] = None

    recorder._audio_state = st
    recorder._buf_audio_stop = stop
    recorder._buf_audio_open = fake_open
    recorder._buf_audio_close = fake_close
    recorder._default_output_info = lambda: (endpoint["name"],
                                             endpoint["peak"])
    recorder._log = logs.append
    recorder._buf_audio_fh = None
    recorder.AUDIO_WATCH_SECONDS = 0.01
    recorder.AUDIO_STALL_TICKS = 2
    recorder.AUDIO_REOPEN_SECONDS = 10
    thread = threading.Thread(target=recorder._buffer_audio_loop, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 2
        while calls["open"] < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        check(calls["open"] >= 2,
              "a loopback stream silent while playing was not reopened")
        check(any("silent while playing" in line for line in logs),
              f"the silent-stream reopen was not logged: {logs!r}")

        endpoint["peak"] = 0.0
        opened = calls["open"]
        time.sleep(0.25)
        check(calls["open"] == opened,
              "a silent endpoint (nothing playing) was reopened")

        endpoint["peak"] = 0.5
        opened = calls["open"]
        st["cb_bytes"] += 1000
        deadline = time.monotonic() + 0.3
        while time.monotonic() < deadline:
            st["cb_bytes"] += 100
            time.sleep(0.01)
        check(calls["open"] == opened,
              "a stream delivering audio while playing was reopened")
    finally:
        stop.set()
        thread.join(2)
        (recorder._audio_state, recorder._buf_audio_stop,
         recorder._buf_audio_open, recorder._buf_audio_close,
         recorder._default_output_info, recorder._log,
         recorder._buf_audio_fh, recorder.AUDIO_WATCH_SECONDS,
         recorder.AUDIO_STALL_TICKS, recorder.AUDIO_REOPEN_SECONDS) = original


def test_manual_audio_reopens_on_switch_and_stall(root):
    import recorder
    original = (recorder._wav, recorder._audio_stop, recorder._audio_ready,
                recorder._audio_ok, recorder._default_output_info,
                recorder._loopback_device, recorder._log,
                recorder.pyaudio.PyAudio, recorder.AUDIO_WATCH_SECONDS,
                recorder.AUDIO_STALL_TICKS, recorder.AUDIO_REOPEN_SECONDS)
    endpoint = {"name": "Speakers (Realtek(R) Audio)", "peak": 0.5}
    instances = []
    logs = []

    class FakeStream:
        def __init__(self, kw):
            self.kw = kw
            self.started = self.closed = False

        def start_stream(self):
            self.started = True

        def stop_stream(self):
            pass

        def close(self):
            self.closed = True

        def feed(self, data):
            if self.started and not self.closed:
                frames = len(data) // (self.kw["channels"] * 2)
                self.kw["stream_callback"](data, frames, None, 0)

    class FakePa:
        def __init__(self):
            self.streams = []
            instances.append(self)

        def open(self, **kw):
            stream = FakeStream(kw)
            self.streams.append(stream)
            return stream

        def terminate(self):
            pass

    stream_path = root / "manual-audio.wav"
    stop = threading.Event()
    ready = threading.Event()
    recorder._wav = stream_path
    recorder._audio_stop = stop
    recorder._audio_ready = ready
    recorder._default_output_info = lambda: (endpoint["name"],
                                             endpoint["peak"])
    recorder._loopback_device = lambda pa, name: {
        "index": 1, "name": f"{name} [Loopback]",
        "defaultSampleRate": 48000, "maxInputChannels": 2}
    recorder._log = logs.append
    recorder.pyaudio.PyAudio = FakePa
    recorder.AUDIO_WATCH_SECONDS = 0.01
    recorder.AUDIO_STALL_TICKS = 2
    recorder.AUDIO_REOPEN_SECONDS = 0.02
    thread = threading.Thread(target=recorder._audio_loop, daemon=True)
    thread.start()
    try:
        check(ready.wait(2) and len(instances) == 1,
              "manual loopback did not start")
        first = instances[0].streams[0]
        check(first.started, "initial loopback stream was not started")
        tone_a = b"\x11\x00\x12\x00" * 128
        tone_b = b"\x21\x00\x22\x00" * 128
        tone_c = b"\x31\x00\x32\x00" * 128
        first.feed(tone_a)
        time.sleep(0.04)

        endpoint["name"] = "Headphones (JBL Tune 720BT)"
        deadline = time.monotonic() + 2
        while len(instances) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        check(len(instances) >= 2,
              "manual loopback did not follow an output switch")
        check(first.closed, "the old loopback stream was not closed")
        second = instances[-1].streams[0]
        second.feed(tone_b)
        time.sleep(0.04)
        check(any("audio switched" in line for line in logs),
              f"switch was not logged: {logs!r}")

        endpoint["peak"] = 0.0
        opened = len(instances)
        time.sleep(0.08)
        check(len(instances) == opened,
              "a silent endpoint reopened the manual loopback")

        endpoint["peak"] = 0.5
        deadline = time.monotonic() + 2
        while len(instances) == opened and time.monotonic() < deadline:
            time.sleep(0.01)
        check(len(instances) > opened,
              "a silent stream while playing was not reopened")
        check(any("silent while playing" in line for line in logs),
              f"stall reopen was not logged: {logs!r}")
        instances[-1].streams[0].feed(tone_c)
        time.sleep(0.04)
    finally:
        stop.set()
        thread.join(2)
        (recorder._wav, recorder._audio_stop, recorder._audio_ready,
         recorder._audio_ok, recorder._default_output_info,
         recorder._loopback_device, recorder._log,
         recorder.pyaudio.PyAudio, recorder.AUDIO_WATCH_SECONDS,
         recorder.AUDIO_STALL_TICKS,
         recorder.AUDIO_REOPEN_SECONDS) = original
    check(not thread.is_alive(), "manual loopback did not stop")
    with wave.open(str(stream_path), "rb") as wav:
        data = wav.readframes(wav.getnframes())
    for name, tone in (("start", tone_a), ("switch", tone_b),
                       ("stall", tone_c)):
        check(tone in data, f"audio after {name} was lost")


def test_mic_reopens_a_stalled_stream(root):
    import recorder
    original = (recorder._mic_state, recorder._mic_stop, recorder._mic_ready,
                recorder._mic_fh, recorder._mic_session,
                recorder._mic_setting, recorder._mic_device, recorder._log,
                recorder.pyaudio.PyAudio, recorder.BUFFER_DIR,
                recorder.AUDIO_WATCH_SECONDS, recorder.AUDIO_STALL_TICKS,
                recorder.AUDIO_REOPEN_SECONDS)
    instances = []
    logs = []

    class FakeStream:
        def __init__(self, kw):
            self.kw = kw
            self.started = self.closed = False

        def start_stream(self):
            self.started = True

        def stop_stream(self):
            pass

        def close(self):
            self.closed = True

        def feed(self, data):
            if self.started and not self.closed:
                frames = len(data) // (self.kw["channels"] * 2)
                self.kw["stream_callback"](data, frames, None, 0)

    class FakePa:
        def __init__(self):
            self.streams = []
            instances.append(self)

        def open(self, **kw):
            stream = FakeStream(kw)
            self.streams.append(stream)
            return stream

        def terminate(self):
            pass

    stop = threading.Event()
    ready = threading.Event()
    recorder._mic_state = {"pa": None, "stream": None, "dev": None,
                           "rate": 48000, "ch": 1, "t0": 0.0, "frames": 0,
                           "cb_bytes": 0}
    recorder._mic_stop = stop
    recorder._mic_ready = ready
    recorder._mic_fh = None
    recorder._mic_session = None
    recorder._mic_setting = lambda: ""
    recorder._mic_device = lambda pa, name: {
        "index": 2, "name": "Fake Microphone",
        "defaultSampleRate": 48000, "maxInputChannels": 1}
    recorder._log = logs.append
    recorder.pyaudio.PyAudio = FakePa
    recorder.BUFFER_DIR = root
    recorder.AUDIO_WATCH_SECONDS = 0.01
    recorder.AUDIO_STALL_TICKS = 2
    recorder.AUDIO_REOPEN_SECONDS = 0.02
    thread = threading.Thread(target=recorder._mic_loop, daemon=True)
    thread.start()
    try:
        check(ready.wait(2) and len(instances) == 1,
              "microphone capture did not start")
        first = instances[0].streams[0]
        check(first.started, "initial microphone stream was not started")
        tone_a = b"\x11\x00\x12\x00" * 128
        tone_b = b"\x21\x00\x22\x00" * 128
        first.feed(tone_a)
        # A live mic sends callbacks even in silence; that must not reopen.
        deadline = time.monotonic() + 0.25
        while time.monotonic() < deadline:
            first.feed(b"\x00\x00" * 512)
            time.sleep(0.005)
        check(len(instances) == 1,
              "a microphone delivering silent callbacks was reopened")

        deadline = time.monotonic() + 2
        while len(instances) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        check(len(instances) >= 2,
              "a stalled microphone stream was not reopened")
        check(first.closed, "the stalled microphone stream was not closed")
        check(any("microphone silent; reopened" in line for line in logs),
              f"the microphone reopen was not logged: {logs!r}")
        second = instances[-1].streams[0]
        check(second.started, "the reopened microphone stream was not started")
        second.feed(tone_b)
        time.sleep(0.04)
    finally:
        stop.set()
        thread.join(2)
        (recorder._mic_state, recorder._mic_stop, recorder._mic_ready,
         recorder._mic_fh, recorder._mic_session, recorder._mic_setting,
         recorder._mic_device, recorder._log, recorder.pyaudio.PyAudio,
         recorder.BUFFER_DIR, recorder.AUDIO_WATCH_SECONDS,
         recorder.AUDIO_STALL_TICKS, recorder.AUDIO_REOPEN_SECONDS) = original
    check(not thread.is_alive(), "microphone capture did not stop")
    data = b"".join(p.read_bytes() for p in sorted(root.glob("mic_*.pcm")))
    for name, tone in (("start", tone_a), ("reopen", tone_b)):
        check(tone in data, f"microphone audio after {name} was lost")


def test_mic_off_closes_session_after_error(root):
    import recorder
    original = (recorder._mic_state, recorder._mic_stop, recorder._mic_ready,
                recorder._mic_fh, recorder._mic_session,
                recorder._mic_setting, recorder._mic_device, recorder._log,
                recorder.pyaudio.PyAudio, recorder.BUFFER_DIR)
    instances = []

    class FakeStream:
        def __init__(self, kw):
            self.kw = kw
            self.started = self.closed = False

        def start_stream(self):
            self.started = True

        def stop_stream(self):
            pass

        def close(self):
            self.closed = True

        def feed(self, data):
            if self.started and not self.closed:
                frames = len(data) // (self.kw["channels"] * 2)
                self.kw["stream_callback"](data, frames, None, 0)

    class FakePa:
        def __init__(self):
            self.streams = []
            instances.append(self)

        def open(self, **kw):
            stream = FakeStream(kw)
            self.streams.append(stream)
            return stream

        def terminate(self):
            pass

    old_path = root / "mic_1.000.pcm"
    tone_a = b"\x11\x00" * 256
    tone_b = b"\x22\x00" * 256
    old_path.write_bytes(tone_a)
    old_fh = open(old_path, "ab")
    mode = {"value": None}
    stop = threading.Event()
    ready = threading.Event()
    recorder._mic_state = {"pa": None, "stream": None,
                           "dev": {"name": "Fake Microphone"},
                           "rate": 48000, "ch": 1,
                           "t0": time.monotonic(), "frames": len(tone_a) // 2,
                           "cb_bytes": 0}
    recorder._mic_stop = stop
    recorder._mic_ready = ready
    recorder._mic_fh = old_fh
    recorder._mic_session = old_path
    recorder._mic_setting = lambda: mode["value"]
    recorder._mic_device = lambda pa, name: {
        "index": 2, "name": "Fake Microphone",
        "defaultSampleRate": 48000, "maxInputChannels": 1}
    recorder._log = lambda line: None
    recorder.pyaudio.PyAudio = FakePa
    recorder.BUFFER_DIR = root
    thread = threading.Thread(target=recorder._mic_loop, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 2
        while recorder._mic_fh is not None and time.monotonic() < deadline:
            time.sleep(0.01)
        check(recorder._mic_fh is None and old_fh.closed,
              "turning the mic off after a stream error left its PCM open")

        mode["value"] = ""
        check(ready.wait(2) and len(instances) == 1,
              "microphone did not start after being re-enabled")
        new_path = Path(recorder._mic_fh.name)
        check(new_path != old_path and recorder._mic_session == new_path,
              "re-enabled microphone reused the previous PCM session")
        instances[0].streams[0].feed(tone_b)
        time.sleep(0.04)
    finally:
        stop.set()
        thread.join(2)
        (recorder._mic_state, recorder._mic_stop, recorder._mic_ready,
         recorder._mic_fh, recorder._mic_session, recorder._mic_setting,
         recorder._mic_device, recorder._log, recorder.pyaudio.PyAudio,
         recorder.BUFFER_DIR) = original
        if not old_fh.closed:
            old_fh.close()
    check(not thread.is_alive(), "microphone capture did not stop")
    check(tone_a in old_path.read_bytes()
          and tone_b not in old_path.read_bytes(),
          "the previous mic session was appended to after re-enabling")
    fresh = b"".join(p.read_bytes() for p in root.glob("mic_*.pcm")
                     if p != old_path)
    check(tone_b in fresh and tone_a not in fresh,
          "the re-enabled mic did not start a fresh PCM session")


def test_audio_cut_ranges(root):
    import recorder
    data = bytes(range(20))
    first = root / "aud_1.pcm"
    second = root / "aud_2.pcm"
    same = (first, 4, first, 8)
    check(recorder._apply_cuts(data, first, [same]) == data[:4] + data[8:],
          "same-file restart audio was not cut")
    check(recorder._apply_cuts(data, second, [same]) == data,
          "a cut removed another stream's audio")
    span = (first, 16, second, 4)
    check(recorder._apply_cuts(data, first, [span]) == data[:16],
          "restart audio at the end of a chunk was not cut")
    check(recorder._apply_cuts(data, second, [span]) == data[4:],
          "restart audio at the start of a chunk was not cut")


def test_record_audio_cut(root):
    import recorder
    first = root / "aud_1.pcm"
    second = root / "aud_2.pcm"
    original = recorder._buffer_cuts
    recorder._buffer_cuts = []
    try:
        recorder._record_audio_cut({}, {"aud": (first, 4096)})
        check(recorder._buffer_cuts == [(first, 0, first, 4096)],
              f"first chunk cut {recorder._buffer_cuts!r}")
        recorder._buffer_cuts = []
        recorder._record_audio_cut({"aud": (first, 4096)},
                                   {"aud": (first, 4096)})
        check(recorder._buffer_cuts == [],
              "an empty restart gap was recorded as a cut")
        recorder._buffer_cuts = []
        recorder._record_audio_cut({"aud": (first, 4096)},
                                   {"aud": (second, 2048)})
        check(recorder._buffer_cuts == [(first, 4096, second, 2048)],
              f"rotated file cut {recorder._buffer_cuts!r}")
    finally:
        recorder._buffer_cuts = original


def test_pcm_tail_cuts(root):
    import recorder
    original = recorder.BUFFER_DIR
    recorder.BUFFER_DIR = root
    try:
        rate, channels = 1000, 1
        samples = b"\x01" * 4000 + b"\x02" * 2000
        pcm = root / "aud_cut.pcm"
        pcm.write_bytes(samples)
        wav = recorder._pcm_tail("aud_cut.pcm", rate, channels, 2,
                                 time.time() - 0.2, 0.0,
                                 cuts=((pcm, 4000, pcm, 6000),))
        with wave.open(str(wav), "rb") as w:
            data = w.readframes(w.getnframes())
        check(data == samples[:4000],
              "a restart gap in the tail shifted the replay audio")
    finally:
        recorder.BUFFER_DIR = original


def test_pcm_tail_long_cut(root):
    import recorder
    original = recorder.BUFFER_DIR
    recorder.BUFFER_DIR = root
    try:
        rate, channels = 1000, 1
        first = root / "aud_long_1.pcm"
        second = root / "aud_long_2.pcm"
        first.write_bytes(b"\x01" * 2000)
        second.write_bytes(b"\x02" * 14000 + b"\x03" * 6000)
        cuts = ((first, 2000, second, 14000),)
        wav = recorder._pcm_tail("aud_long_*.pcm", rate, channels, 4,
                                 time.time(), 0.0, cuts=cuts)
        with wave.open(str(wav), "rb") as w:
            data = w.readframes(w.getnframes())
        check(data == b"\x01" * 2000 + b"\x03" * 6000,
              "a restart gap longer than 5 s lost the start of the replay")
    finally:
        recorder.BUFFER_DIR = original


def test_mic_tail_ignores_the_previous_session(root):
    import recorder
    original = (recorder.BUFFER_DIR, recorder._mic_setting, recorder._mic_lock,
                recorder._mic_fh, recorder._mic_state, recorder._mic_session)
    old = root / "mic_9999999998.000.pcm"
    new = root / "mic_9999999999.000.pcm"
    old.write_bytes(b"\x01" * 2000)
    new.write_bytes(b"\x02" * 2000)
    recorder.BUFFER_DIR = root
    recorder._mic_setting = lambda: ""
    recorder._mic_lock = threading.Lock()
    recorder._mic_fh = None
    recorder._mic_state = {"rate": 1000, "ch": 1, "dev": {"name": ""}}
    recorder._mic_session = new
    try:
        wav = recorder._mic_tail(2, time.time(), manual=True)
        with wave.open(str(wav), "rb") as w:
            data = w.readframes(w.getnframes())
        check(data == b"\x00" * 2000 + b"\x02" * 2000,
              "mic audio from before the mic was re-enabled leaked into a save")
    finally:
        old.unlink(missing_ok=True)
        new.unlink(missing_ok=True)
        (recorder.BUFFER_DIR, recorder._mic_setting, recorder._mic_lock,
         recorder._mic_fh, recorder._mic_state, recorder._mic_session) = original


def test_recycle_flags(root):
    import ctypes
    import studio
    shell = ctypes.windll.shell32
    seen = {}

    def fake(op):
        seen["flags"] = op._obj.fFlags
        op._obj.aborted = seen.get("abort", 0)
        return 0

    shell.SHFileOperationW = fake
    try:
        path = root / "recycle.mp4"
        path.write_bytes(b"x")
        check(studio.recycle(path), "recycling a clip reported failure")
        check(seen["flags"] & 0x0040, "delete lost the Recycle Bin flag")
        check(seen["flags"] & 0x4000,
              "a clip too big for the bin would vanish without a warning")
        seen["abort"] = 1
        check(not studio.recycle(path),
              "a cancelled delete still dropped the clip from the library")
    finally:
        del shell.SHFileOperationW


def test_installer_preserves_taskbar_pin(root):
    script = (Path(__file__).with_name("installer")
              / "Fragloop.iss").read_text(encoding="utf-8")
    check('Type: files; Name: "{app}\\Fragloop.exe"\n' not in script,
          "installer deletes the pinned executable during an update")
    check("function IsUpgrade" in script
          and 'Check: not IsUpgrade' in script,
          "installer rewrites the Start Menu shortcut (taskbar pin) on upgrade")


def test_uninstall(root):
    if os.name != "nt":
        return
    powershell = (Path(os.environ.get("SystemRoot", r"C:\Windows"))
                  / "System32" / "WindowsPowerShell" / "v1.0"
                  / "powershell.exe")
    if not powershell.exists():
        return
    script = Path(__file__).with_name("installer") / "uninstall.ps1"
    base = root / "uninstall check"
    app_dir = base / "app folder"
    data_dir = base / "data folder"
    media_dir = base / "media folder"
    start_lnk = base / "start menu" / "Fragloop.lnk"
    desktop_lnk = base / "desktop" / "Fragloop.lnk"
    for folder in (app_dir, data_dir, media_dir, start_lnk.parent,
                   desktop_lnk.parent):
        folder.mkdir(parents=True, exist_ok=True)
    (app_dir / "Fragloop.exe").write_bytes(b"exe")
    (data_dir / "recorder.log").write_text("log")
    (media_dir / "clip.mp4").write_bytes(b"clip")
    part = media_dir / "clip.part.mp4"
    part.write_bytes(b"part")
    start_lnk.write_bytes(b"lnk")
    desktop_lnk.write_bytes(b"lnk")
    (app_dir / "ffmpeg.exe").write_bytes(b"exe")
    (app_dir / "ffprobe.exe").write_bytes(b"exe")
    (app_dir / "uninstall.ps1").write_text("# dummy")
    (app_dir / "Uninstall.bat").write_text("@echo off")
    internal = app_dir / "_internal"
    internal.mkdir()
    (internal / "python312.dll").write_bytes(b"dll")
    (app_dir / "keep.txt").write_text("keep")
    profile = base / "profile"
    profile.mkdir()
    child_env = dict(os.environ)
    for name in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "PUBLIC"):
        child_env[name] = str(profile)

    def run_uninstall(*switches, dry_run=True):
        args = [str(powershell), "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(script),
                "-AppDir", str(app_dir),
                "-DataDir", str(data_dir),
                "-MediaDir", str(media_dir),
                "-SettingsKey", r"HKCU:\Software\FragloopUninstallCheck",
                "-RunKey", r"HKCU:\Software\FragloopUninstallCheck\Run",
                "-RunValue", "Fragloop",
                "-StartMenuLnk", str(start_lnk),
                "-DesktopLnk", str(desktop_lnk)]
        if dry_run:
            args.append("-DryRun")
        args.extend(switches)
        return subprocess.run(args, capture_output=True, check=False,
                              text=True, timeout=60, env=child_env)

    removed = run_uninstall("-RemoveRecordings")
    check(removed.returncode == 0,
          f"uninstall dry run failed: {removed.stderr}")
    for expected in (
        f"Would remove app data: {data_dir}",
        f"Would remove Start menu shortcut: {start_lnk}",
        f"Would remove desktop shortcut: {desktop_lnk}",
        f"Would remove recordings and screenshots: {media_dir}",
        f"Would remove app files: {app_dir}",
        "Done.",
    ):
        check(expected in removed.stdout,
              f"uninstall dry run missed: {expected}\n{removed.stdout}")
    check((data_dir / "recorder.log").exists(),
          "dry run deleted app data")
    check((media_dir / "clip.mp4").exists(),
          "dry run deleted recordings")
    check((app_dir / "Fragloop.exe").exists(),
          "dry run deleted the app")

    kept = run_uninstall("-KeepRecordings")
    check(kept.returncode == 0,
          f"uninstall keep run failed: {kept.stderr}")
    check(f"Keeping recordings and screenshots: {media_dir}" in kept.stdout,
          f"uninstall did not keep recordings\n{kept.stdout}")
    # PowerShell reports FullName in its long form even when TEMP used the 8.3
    # name, so match the file's name rather than Python's spelling of the path.
    check(any(line.startswith("Would remove leftover:")
              and line.endswith(part.name)
              for line in kept.stdout.splitlines()),
          f"uninstall did not clean a part file\n{kept.stdout}")
    check(part.exists(), "dry run deleted a part file")
    check((media_dir / "clip.mp4").exists(),
          "dry run deleted a kept recording")

    live = run_uninstall("-Yes", "-KeepRecordings",
                         "-ProcessName", "FragloopUninstallCheck",
                         dry_run=False)
    check(live.returncode == 0,
          f"uninstall run failed: {live.stderr}\n{live.stdout}")
    check(f"Removed app data: {data_dir}" in live.stdout,
          f"uninstall did not remove app data\n{live.stdout}")
    check(not data_dir.exists(), "uninstall left app data")
    check(not part.exists(), "uninstall left a part file")
    check((media_dir / "clip.mp4").exists(),
          "uninstall deleted kept recordings")
    check(not start_lnk.exists(), "uninstall left the Start menu shortcut")
    check(not desktop_lnk.exists(), "uninstall left the desktop shortcut")
    check("The Fragloop files will be removed after this window closes"
          in live.stdout, f"uninstall did not schedule the app removal\n{live.stdout}")
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and (
            (app_dir / "Fragloop.exe").exists() or internal.exists()):
        time.sleep(0.1)
    check(not (app_dir / "Fragloop.exe").exists(),
          "uninstall left Fragloop.exe")
    check(not internal.exists(), "uninstall left _internal")
    check((app_dir / "keep.txt").exists(),
          "uninstall deleted an unrelated file")


def test_thumbnail_png_failure_not_cached(root):
    media = root / "png-thumb-fail"
    thumbs = root / "png-thumb-fail-cache"
    media.mkdir()
    thumbs.mkdir()
    shot = media / "shot.png"
    make_png(shot)

    class FakeImage:
        def size(self):
            return studio.QSize(32, 18)

        def copy(self, rect):
            return self

        def scaled(self, *args):
            return self

        def save(self, name):
            Path(name).write_bytes(b"partial")
            return False

    original = (studio.THUMB_DIR, studio.load_image)
    studio.THUMB_DIR = thumbs
    studio.load_image = lambda path: FakeImage()
    try:
        check(_real_thumbnail(shot) is None,
              "a failed PNG thumbnail save was reported as a thumbnail")
    finally:
        studio.THUMB_DIR, studio.load_image = original
    check(not list(thumbs.glob("*.png")),
          "a failed PNG thumbnail left files in the cache")


def test_corrupt_thumbnail_cache_is_rebuilt(root):
    media = root / "corrupt-thumb"
    thumbs = root / "corrupt-thumb-cache"
    media.mkdir()
    thumbs.mkdir()
    shot = media / "shot.png"
    make_png(shot)
    bad_shot = thumbs / f"{studio._cache_prefix(shot)}_shot.png"
    bad_shot.write_bytes(b"not an image")
    clip = media / "clip.mp4"
    clip.write_bytes(b"x")
    bad_clip = thumbs / f"{studio._cache_prefix(clip)}_v2.png"
    bad_clip.write_bytes(b"not an image")

    def good_run(args):
        check(QImage(16, 9, QImage.Format_RGB32).save(args[-1]),
              "could not write the rebuilt frame")
        return SimpleNamespace(returncode=0)

    original = (studio.THUMB_DIR, studio.duration, studio._run)
    studio.THUMB_DIR = thumbs
    studio.duration = lambda path: 10.0
    studio._run = good_run
    try:
        check(_real_thumbnail(shot) == bad_shot,
              "a corrupt screenshot cache was not rebuilt")
        check(studio.load_image(bad_shot) is not None,
              "the rebuilt screenshot cache is unreadable")
        check(_real_thumbnail(clip) == bad_clip,
              "a corrupt clip cache was not rebuilt")
        check(studio.load_image(bad_clip) is not None,
              "the rebuilt clip cache is unreadable")
    finally:
        studio.THUMB_DIR, studio.duration, studio._run = original


def test_strip_frame_failures_keep_positions(root):
    image = QImage(4, 4, QImage.Format_RGB32)
    image.fill(0xFF0000)
    original = studio.extract_frames
    studio.extract_frames = lambda path, times, width: [None, image, None]
    try:
        loader = studio._StripLoader(Path("x"), 30.0, 3)
        got = []
        loader.ready.connect(got.append)
        loader._run()
    finally:
        studio.extract_frames = original
    check(len(got) == 1 and len(got[0]) == 3,
          f"a failed strip frame shifted the others: {got!r}")
    check(got[0][0] is None and got[0][1] is not None and got[0][2] is None,
          "strip frames lost their time slots")
    timeline = studio.TrimTimeline(30.0)
    timeline.resize(300, 132)
    timeline.set_frames(got[0])
    check(not timeline.grab().isNull(),
          "a timeline with a missing strip frame did not paint")


def test_corrupt_strip_cache_is_rebuilt(root):
    folder = root / "bad-strip"
    folder.mkdir()
    clip = folder / "bad.mp4"
    clip.write_bytes(b"x")
    dest = studio.strip_cache_path(clip)
    check(dest is not None, "no strip cache path")
    dest.write_bytes(b"not an image")

    original = (studio.duration, studio.video_size, studio.extract_frame)
    studio.duration = lambda path: 10.0
    studio.video_size = lambda path: (1920, 1080)
    studio.extract_frame = lambda path, seconds, width: QImage(
        width, 90, QImage.Format_RGB32)
    try:
        studio.StripCache().request(clip)
        check(wait_for(lambda: len(studio.load_strip(clip))
                       == studio.STRIP_FRAMES, timeout=2.0),
              "a corrupt filmstrip cache was not rebuilt")
    finally:
        studio.duration, studio.video_size, studio.extract_frame = original
        dest.unlink(missing_ok=True)


def test_narrow_strip_cache_is_rebuilt(root):
    folder = root / "narrow-strip"
    folder.mkdir()
    clip = folder / "narrow.mp4"
    clip.write_bytes(b"x")
    dest = studio.strip_cache_path(clip)
    check(dest is not None, "no strip cache path")
    studio.THUMB_DIR.mkdir(parents=True, exist_ok=True)
    narrow = QImage(1, 1, QImage.Format_RGB32)
    narrow.fill(0x2a3340)
    check(narrow.save(str(dest)), "could not write a narrow strip")

    original = (studio.duration, studio.video_size, studio.extract_frame)
    studio.duration = lambda path: 10.0
    studio.video_size = lambda path: (1920, 1080)
    studio.extract_frame = lambda path, seconds, width: QImage(
        width, 90, QImage.Format_RGB32)
    try:
        check(studio.build_strip(clip) == dest,
              "a narrow cached strip was not rebuilt")
        check(len(studio.load_strip(clip)) == studio.STRIP_FRAMES,
              "the rebuilt strip lost its frames")
    finally:
        studio.duration, studio.video_size, studio.extract_frame = original
        dest.unlink(missing_ok=True)


def test_stale_thumbnail_parts_are_pruned(root):
    thumbs = root / "thumb-parts"
    thumbs.mkdir()
    old = thumbs / "clip_123_v2.part.png"
    old.write_bytes(b"x")
    stamp = time.time() - studio.PART_MAX_AGE - 60
    os.utime(old, (stamp, stamp))
    fresh = thumbs / "shot_456_shot.part.png"
    fresh.write_bytes(b"x")
    os.utime(fresh, None)
    original = studio.THUMB_DIR
    studio.THUMB_DIR = thumbs
    try:
        studio.prune_thumb_cache()
    finally:
        studio.THUMB_DIR = original
    check(not old.exists(), "a crashed thumbnail part was kept")
    check(fresh.exists(), "an active thumbnail part was pruned")


def test_same_stem_clips_keep_separate_cache(root):
    first = root / "first"
    second = root / "second"
    first.mkdir()
    second.mkdir()
    a = first / "clip.png"
    b = second / "clip.png"
    make_png(a)
    image = QImage(32, 18, QImage.Format_RGB32)
    image.fill(0xaa2222)
    check(image.save(str(b)), f"could not write {b}")
    os.utime(a, (500, 500))
    os.utime(b, (500, 500))
    thumbs = root / "same-stem-cache"
    thumbs.mkdir()
    original = studio.THUMB_DIR
    studio.THUMB_DIR = thumbs
    try:
        thumb_a = _real_thumbnail(a)
        thumb_b = _real_thumbnail(b)
        check(thumb_a and thumb_b and thumb_a != thumb_b,
              "same-named screenshots in different folders shared a thumbnail")
        check(studio.load_image(thumb_a) is not None
              and studio.load_image(thumb_b) is not None,
              "a same-stem thumbnail is unreadable")
        check(studio.cached_thumbnail(a) is not None
              and studio.cached_thumbnail(b) is not None,
              "a same-stem thumbnail was not found in the cache")

        clip_a = first / "take.mp4"
        clip_b = second / "take.mp4"
        clip_a.write_bytes(b"x")
        clip_b.write_bytes(b"x")
        os.utime(clip_a, (600, 600))
        os.utime(clip_b, (600, 600))
        check(studio.strip_cache_path(clip_a) != studio.strip_cache_path(clip_b),
              "same-named clips in different folders shared a filmstrip")
    finally:
        studio.THUMB_DIR = original


def test_select_all_hidden_for_pending_rows(root):
    """A library of only saving rows has nothing to select."""
    part = root / "2026-11-27_00-00-00_replay.part.mp4"
    part.write_bytes(b"x")
    os.utime(part, None)
    row = row_for(part)
    check(row.pending, "part row not marked as saving")

    listing = studio.QVBoxLayout()
    listing.addWidget(row)
    listing.addStretch(1)
    fake = SimpleNamespace(list=listing, _selected=set(),
                           bulk_delete=QPushButton(),
                           bulk_send=QPushButton(),
                           select_all=QPushButton())
    studio.Studio._update_selection_ui(fake)
    check(fake.select_all.isHidden(),
          "Select all is offered when every row is still saving")
    row.close()
    row.deleteLater()
    app.processEvents()


def test_trim_marks_reject_collapse(root):
    """I / O on the opposite edge must not zero the selection."""

    def fake(playhead, start=0.0, end=10.0):
        timeline = SimpleNamespace(playhead=playhead, start=start, end=end)

        def set_range(a, b):
            timeline.start = max(0.0, a)
            timeline.end = max(timeline.start, b)
        timeline.set_range = set_range
        view = SimpleNamespace(timeline=timeline, shown=[], warned=[])
        view._push_history = lambda: None
        view._range_changed = lambda a, b: view.shown.append((a, b))
        view._seeked = lambda seconds: None
        view._warn = view.warned.append
        return view

    out_at_in = fake(0.0)
    studio.TrimDialog.set_end_here(out_at_in)
    check(out_at_in.timeline.end == 10.0,
          "O at the in point collapsed the range")
    check(out_at_in.warned,
          "O at the in point did not explain why")

    in_at_out = fake(10.0)
    studio.TrimDialog.set_start_here(in_at_out)
    check(in_at_out.timeline.start == 0.0,
          "I at the out point collapsed the range")
    check(in_at_out.warned,
          "I at the out point did not explain why")

    valid = fake(4.0)
    studio.TrimDialog.set_end_here(valid)
    check(valid.timeline.end == 4.0, "O inside the range did not trim")
    check(not valid.warned, "a valid O press was rejected")


def test_replay_label_boundaries(root):
    check(studio.replay_label(0) == "0 min", "a zero replay label")
    check(studio.replay_label(59.9) == "0:59",
          "a sub-minute replay label dropped its seconds")
    check(studio.replay_label(60.9) == "1 min",
          "a 60-second replay label kept a second field")


def test_clock_text(root):
    check(studio.clock(-1) == "0:00",
          "a negative clock value should clamp to zero")
    check(studio.clock(0) == "0:00", "zero seconds should read 0:00")
    check(studio.clock(65) == "1:05", "clock miscounted a minute")
    check(studio.clock(3661) == "1:01:01",
          "a clip over an hour should show an hour field")


def test_time_format_rolls_over_an_hour(root):
    check(studio.format_time(3599.9996) == "1:00:00.000",
          "milliseconds did not roll over to the next hour")
    check(studio.format_ruler(3599.6) == "01:00:00",
          "the ruler did not round up to the next hour")
    check(studio.format_ruler(3599.4) == "00:59:59",
          "the ruler did not round down below the hour")


def test_size_text_boundaries(root):
    check(studio.size_text(2**20 - 1) == "1 MB",
          "a byte short of 1 MB should round up to 1 MB")
    check(studio.size_text(2**20 - 512) == "1 MB",
          "1 MB minus half a KB should round up to 1 MB")
    check(studio.size_text(2**20 - 513) == "1023 KB",
          "1023.5 KB should stay in KB")
    check(studio.size_text(2**30 - 1) == "1.00 GB",
          "a byte short of 1 GB should round up to 1 GB")
    check(studio.size_text(2**30 - 2**19) == "1.00 GB",
          "1 GB minus half a MB should round up to 1 GB")
    check(studio.size_text(2**30 - 2**19 - 1) == "1023 MB",
          "1023.5 MB should stay in MB")


def test_thumbnail_missing_source(root):
    missing = root / "missing-thumb.png"
    check(_real_thumbnail(missing) is None,
          "a missing screenshot produced a thumbnail")
    check(_real_thumbnail(missing.with_suffix(".mp4")) is None,
          "a missing clip produced a thumbnail")


def test_short_clip_thumbnail_seek(root):
    """A sub-second clip must seek inside itself, not past its end."""
    media = root / "short-thumb"
    thumbs = root / "short-thumb-cache"
    media.mkdir()
    thumbs.mkdir()
    clip = media / "short.mp4"
    clip.write_bytes(b"x")
    seeks = []

    def fake_run(args):
        ss = float(args[args.index("-ss") + 1])
        seeks.append(ss)
        # Like ffmpeg: a seek past the end writes no frame and still succeeds.
        if ss < 0.5:
            check(QImage(16, 9, QImage.Format_RGB32).save(args[-1]),
                  "could not write the extracted frame")
        return SimpleNamespace(returncode=0)

    original = (studio.THUMB_DIR, studio.duration, studio._run)
    studio.THUMB_DIR = thumbs
    studio.duration = lambda path: 0.5
    studio._run = fake_run
    try:
        thumb = _real_thumbnail(clip)
    finally:
        studio.THUMB_DIR, studio.duration, studio._run = original
    check(thumb is not None, "a sub-second clip got no thumbnail")
    check(seeks and all(0 <= seek < 0.5 for seek in seeks),
          f"thumbnail seek landed outside the 0.5s clip: {seeks!r}")


def test_infinite_time_is_not_fatal(root):
    for seconds in (float("inf"), float("-inf")):
        try:
            text = studio.format_time(seconds)
            ruler = studio.format_ruler(seconds)
        except Exception as e:
            raise AssertionError(
                f"{seconds!r} seconds raised {type(e).__name__}: {e}")
        check(text == "0:00.000", f"{seconds!r} seconds showed {text!r}")
        check(ruler == "00:00:00", f"{seconds!r} ruler showed {ruler!r}")


def test_float_replay_lengths(root):
    label = studio.replay_label(90.0)
    minute = studio.replay_label(60.0)
    text = studio.replay_length_text(90.0)
    check(label == "1:30", f"float 90 s label {label!r}")
    check(minute == "1 min", f"float one-minute label {minute!r}")
    check(text == "1 min 30 s", f"float length text {text!r}")


def test_zero_width_frame_is_empty(root):
    check(studio.fit_frame_height(0, 1920, 1080) == 0,
          "a zero-width frame got a height")
    check(studio.fit_frame_height(-10, 1920, 1080) == 0,
          "a negative-width frame got a height")


def test_thumbnail_cache_tracks_subsecond_mtime(root):
    clip = root / "subsecond.mp4"
    clip.write_bytes(b"x")
    os.utime(clip, (100.1, 100.1))
    first = studio._cache_prefix(clip)
    os.utime(clip, (100.9, 100.9))
    second = studio._cache_prefix(clip)
    check(first != second,
          "a same-second overwrite reused the old thumbnail cache")


def test_thumbnail_survives_a_blocked_cache_write(root):
    shot = root / "blocked-thumb.png"
    make_png(shot)
    thumbs = root / "blocked-thumb-cache"
    thumbs.mkdir()

    class LockedOs:
        def __getattr__(self, name):
            return getattr(os, name)

        def replace(self, src, dst):
            raise OSError("cache locked")

    original = (studio.THUMB_DIR, studio.os)
    studio.THUMB_DIR = thumbs
    studio.os = LockedOs()
    try:
        thumb = _real_thumbnail(shot)
    finally:
        studio.THUMB_DIR, studio.os = original
    check(thumb is not None,
          "a blocked cache write lost a valid screenshot thumbnail")
    check(studio.load_image(thumb) is not None,
          "the fallback thumbnail is unreadable")


def test_thumbnail_survives_a_blocked_cache_dir(root):
    shot = root / "blocked-cache-dir.png"
    make_png(shot)
    blocked = root / "not-a-thumb-cache"
    blocked.write_bytes(b"x")
    original = studio.THUMB_DIR
    studio.THUMB_DIR = blocked / "cache"
    try:
        thumb = _real_thumbnail(shot)
    finally:
        studio.THUMB_DIR = original
    check(thumb is None,
          "a blocked thumbnail cache directory returned a thumbnail")


def test_pcm_tail_zero_duration_is_empty(root):
    import recorder
    original = recorder.BUFFER_DIR
    recorder.BUFFER_DIR = root
    frames = {}
    try:
        rate, channels = 48000, 2
        (root / "aud_zero.pcm").write_bytes(b"\x01\x00" * rate * channels)
        for seconds in (0, -1):
            wav = recorder._pcm_tail("aud_*.pcm", rate, channels, seconds,
                                     time.time(), 0.0)
            with wave.open(str(wav), "rb") as w:
                frames[seconds] = w.getnframes()
    finally:
        recorder.BUFFER_DIR = original
    check(frames[0] == 0,
          f"a zero-duration tail kept {frames[0]} frames")
    check(frames[-1] == 0,
          f"a negative-duration tail kept {frames[-1]} frames")


def test_replay_save_avoids_existing_mkv(root):
    import datetime as real_datetime
    import recorder
    replay = root / "replay-mkv"
    replay.mkdir()
    existing = replay / "2026-12-14_12-00-00_replay.mkv"
    existing.write_bytes(b"old")
    seg = root / "replay-mkv-segment.mkv"
    seg.write_bytes(b"segment")
    old = time.time() - 5
    os.utime(seg, (old, old))
    written = []

    def mux(chosen, listfile, part):
        part.write_bytes(b"muxed")
        return 10.0

    def concat(chosen, listfile, out):
        written.append(out)
        out.write_bytes(b"new")
        return True

    fixed = real_datetime.datetime(2026, 12, 14, 12, 0, 0)
    original = (recorder._closed_segments, recorder._mux_buffer_segments,
                recorder._concat_only, recorder.os, recorder._log,
                recorder._notify, recorder.REPLAY_DIR, recorder.BUFFER_DIR,
                recorder.OUT_DIR, recorder._buffer_on, recorder._quitting,
                recorder._save_lock, recorder.datetime)
    recorder._closed_segments = lambda: [seg]
    recorder._mux_buffer_segments = mux
    recorder._concat_only = concat
    recorder.os = SimpleNamespace(
        replace=lambda src, dst: (_ for _ in ()).throw(OSError("locked")))
    recorder._log = lambda text: None
    recorder._notify = lambda text: None
    recorder.REPLAY_DIR = replay
    recorder.BUFFER_DIR = root
    recorder.OUT_DIR = root
    recorder._buffer_on = True
    recorder._quitting = False
    recorder._save_lock = threading.Lock()
    recorder.datetime = SimpleNamespace(
        datetime=SimpleNamespace(now=lambda: fixed))
    try:
        recorder._save_replay()
    finally:
        (recorder._closed_segments, recorder._mux_buffer_segments,
         recorder._concat_only, recorder.os, recorder._log,
         recorder._notify, recorder.REPLAY_DIR, recorder.BUFFER_DIR,
         recorder.OUT_DIR, recorder._buffer_on, recorder._quitting,
         recorder._save_lock, recorder.datetime) = original
    check(existing.read_bytes() == b"old",
          "a replay save overwrote an earlier .mkv fallback")
    check(len(written) == 1 and written[0].read_bytes() == b"new",
          f"the fallback replay was not saved beside the old one: {written!r}")


def test_screenshot_rename_failure_keeps_capture(root):
    import recorder
    shots = root / "shot-rename"
    real_replace = recorder.os.replace
    replacements = []
    notices = []

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"png")
        return SimpleNamespace(returncode=0)

    def locked_once(src, dst):
        replacements.append(dst)
        if len(replacements) == 1:
            raise OSError("target locked")
        real_replace(src, dst)

    original = (recorder.SHOT_DIR, recorder.subprocess.run, recorder._notify,
                recorder._log, recorder.os)
    recorder.SHOT_DIR = shots
    recorder.subprocess.run = fake_run
    recorder._notify = notices.append
    recorder._log = lambda text: None
    recorder.os = SimpleNamespace(replace=locked_once)
    try:
        recorder._take_screenshot()
    finally:
        (recorder.SHOT_DIR, recorder.subprocess.run, recorder._notify,
         recorder._log, recorder.os) = original
    pngs = [p for p in shots.glob("*.png") if ".part." not in p.name]
    check(len(pngs) == 1,
          f"a blocked screenshot rename left {len(pngs)} captures")
    check(any(text.startswith("Screenshot saved") for text in notices),
          f"no saved notice after the fallback: {notices!r}")


def test_screenshot_retry_never_overwrites_an_older_capture(root):
    import datetime as real_datetime
    import recorder
    shots = root / "shot-retry-names"
    shots.mkdir()
    fixed = real_datetime.datetime(2026, 12, 14, 12, 0, 0)
    stamp = fixed.strftime("%Y-%m-%d_%H-%M-%S")
    base = shots / f"{stamp}_screenshot.png"
    second = shots / f"{stamp}_screenshot_2.png"
    base.write_bytes(b"older base")
    second.write_bytes(b"older second")
    targets = []
    notices = []
    real_replace = recorder.os.replace

    def fail_first(src, dst):
        targets.append(dst)
        if len(targets) == 1:
            raise OSError("target locked")
        real_replace(src, dst)

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"new capture")
        return SimpleNamespace(returncode=0)

    original = (recorder.SHOT_DIR, recorder.subprocess.run, recorder._notify,
                recorder._log, recorder.os, recorder.datetime)
    recorder.SHOT_DIR = shots
    recorder.subprocess.run = fake_run
    recorder._notify = notices.append
    recorder._log = lambda text: None
    recorder.os = SimpleNamespace(replace=fail_first)
    recorder.datetime = SimpleNamespace(
        datetime=SimpleNamespace(now=lambda: fixed))
    try:
        recorder._take_screenshot()
    finally:
        (recorder.SHOT_DIR, recorder.subprocess.run, recorder._notify,
         recorder._log, recorder.os, recorder.datetime) = original
    check(base.read_bytes() == b"older base",
          "screenshot retry overwrote the base capture")
    check(second.read_bytes() == b"older second",
          "screenshot retry overwrote an earlier numbered capture")
    check([p.name for p in targets]
          == [f"{stamp}_screenshot_3.png", f"{stamp}_screenshot_4.png"],
          f"screenshot retry targets were wrong: {targets!r}")
    check((shots / f"{stamp}_screenshot_4.png").read_bytes()
          == b"new capture",
          "the screenshot was not saved under the next free name")
    check(any(text.startswith("Screenshot saved") for text in notices),
          f"the saved screenshot was not reported: {notices!r}")


def test_replay_save_drops_a_vanished_segment(root):
    import recorder
    replay = root / "replay-gone"
    replay.mkdir()
    seg = root / "replay-gone-segment.mkv"
    seg.write_bytes(b"segment")
    old = time.time() - 5
    os.utime(seg, (old, old))
    gone = root / "replay-gone-missing.mkv"
    seen = {}

    def mux(chosen, listfile, part):
        seen["chosen"] = list(chosen)
        return 0

    original = (recorder._closed_segments, recorder._save_segments,
                recorder._mux_buffer_segments, recorder._log,
                recorder._notify, recorder.REPLAY_DIR, recorder.BUFFER_DIR,
                recorder.OUT_DIR, recorder._buffer_on, recorder._quitting,
                recorder._save_lock)
    recorder._closed_segments = lambda: [seg, gone]
    recorder._save_segments = lambda: 10
    recorder._mux_buffer_segments = mux
    recorder._log = lambda text: None
    recorder._notify = lambda text: None
    recorder.REPLAY_DIR = replay
    recorder.BUFFER_DIR = root
    recorder.OUT_DIR = root
    recorder._buffer_on = True
    recorder._quitting = False
    recorder._save_lock = threading.Lock()
    try:
        recorder._save_replay()
    finally:
        (recorder._closed_segments, recorder._save_segments,
         recorder._mux_buffer_segments, recorder._log, recorder._notify,
         recorder.REPLAY_DIR, recorder.BUFFER_DIR, recorder.OUT_DIR,
         recorder._buffer_on, recorder._quitting,
         recorder._save_lock) = original
    check(seen.get("chosen") == [seg],
          f"a vanished segment kept the replay from saving: {seen!r}")


def test_replay_save_survives_stat_race(root):
    import recorder
    replay = root / "replay-race"
    replay.mkdir()
    old = root / "replay-race-old.mkv"
    old.write_bytes(b"segment")
    past = time.time() - 5
    os.utime(old, (past, past))
    stamp = old.stat()

    class Vanishing:
        name = "buf_race.mkv"

        def __init__(self):
            self.calls = 0

        def stat(self):
            self.calls += 1
            if self.calls > 1:
                raise OSError("segment vanished")
            return stamp

    newest = Vanishing()
    seen = {}

    def mux(chosen, listfile, part):
        seen["chosen"] = list(chosen)
        part.write_bytes(b"muxed")
        return 1.0

    original = (recorder._closed_segments, recorder._save_segments,
                recorder._mux_buffer_segments, recorder._log,
                recorder._notify, recorder.REPLAY_DIR, recorder.BUFFER_DIR,
                recorder.OUT_DIR, recorder._buffer_on, recorder._quitting,
                recorder._save_lock)
    notices = []
    recorder._closed_segments = lambda: [old, newest]
    recorder._save_segments = lambda: 10
    recorder._mux_buffer_segments = mux
    recorder._log = lambda text: None
    recorder._notify = notices.append
    recorder.REPLAY_DIR = replay
    recorder.BUFFER_DIR = root
    recorder.OUT_DIR = root
    recorder._buffer_on = True
    recorder._quitting = False
    recorder._save_lock = threading.Lock()
    try:
        recorder._save_replay()
    finally:
        (recorder._closed_segments, recorder._save_segments,
         recorder._mux_buffer_segments, recorder._log, recorder._notify,
         recorder.REPLAY_DIR, recorder.BUFFER_DIR, recorder.OUT_DIR,
         recorder._buffer_on, recorder._quitting,
         recorder._save_lock) = original
    check(seen.get("chosen") == [old, newest],
          f"a segment vanishing between stats blocked the save: {seen!r}")
    check(newest.calls == 1,
          f"replay save probed the newest segment {newest.calls} times")
    check(any("Saved" in n for n in notices),
          f"no saved notice after the stat race: {notices!r}")


def test_mux_skips_a_vanished_segment(root):
    import recorder
    good = root / "mux-good-segment.mkv"
    good.write_bytes(b"segment")
    gone = root / "mux-gone-segment.mkv"
    seen = []

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"muxed")
        return SimpleNamespace(returncode=0)

    original = (recorder._segment_durations, recorder._buffer_audio_tail,
                recorder._mic_tail, recorder._concat_lines,
                recorder.subprocess.run)
    recorder._segment_durations = lambda chosen: [1.0 for _ in chosen]
    recorder._buffer_audio_tail = lambda *a, **k: None
    recorder._mic_tail = lambda *a, **k: None
    recorder._concat_lines = (
        lambda chosen, listfile, durations=None: seen.append(list(chosen)))
    recorder.subprocess.run = fake_run
    try:
        dur = recorder._mux_buffer_segments(
            [good, gone], root / "mux-list.txt", root / "mux-part.mp4")
    finally:
        (recorder._segment_durations, recorder._buffer_audio_tail,
         recorder._mic_tail, recorder._concat_lines,
         recorder.subprocess.run) = original
    check(dur == 1.0, f"a vanished segment stopped the mux: {dur!r}")
    check(seen and seen[0] == [good],
          f"the mux did not retry without the vanished segment: {seen!r}")


def test_seek_bar_zero_length(root):
    seek = studio.SeekBar(0.0)
    seek.resize(200, 24)
    hits = []
    seek.seeked.connect(hits.append)
    QTest.mouseClick(seek, Qt.LeftButton, pos=QPoint(100, 12))
    check(not hits, "a zero-length seek bar emitted a seek")
    seek.set_value(5.0)
    check(seek.value == 0.0, "a zero-length seek bar kept a value")
    check(not seek.grab().isNull(), "a zero-length seek bar did not paint")

def test_seek_bar_value_clamps(root):
    seek = studio.SeekBar(120.0)
    seek.resize(400, 24)
    seek.set_value(-5.0)
    check(seek.value == 0.0, "a negative seek value was kept")
    seek.set_value(500.0)
    check(seek.value == 120.0, "a seek value past the end was kept")
    seek.set_range(-5.0, 500.0)
    check(seek.start == 0.0 and seek.end == 120.0,
          "a seek range outside the clip was not clamped")
    seek.set_range(30.0, 10.0)
    check(seek.start == 30.0 and seek.end == 30.0,
          "a backwards seek range was not ordered")

def test_seek_bar_leave_clears_hover(root):
    seek = studio.SeekBar(120.0)
    seek.resize(400, 24)
    seek._hover = True
    seek.leaveEvent(QEvent(QEvent.Leave))
    check(not seek._hover, "leaving the seek bar kept its hover state")

def test_timeline_zero_length_is_stable(root):
    timeline = studio.TrimTimeline(0.0)
    timeline.resize(300, 132)
    timeline.set_range(1.0, 2.0)
    check(timeline.start == 0.0 and timeline.end == 0.0,
          "a zero-length timeline got a range")
    check(timeline.pps() == 0.0, "a zero-length timeline got a scale")
    check(timeline.view_span() == 0.0, "a zero-length timeline spans time")


def test_timeline_trim_keeps_minimum_range(root):
    timeline = studio.TrimTimeline(10.0)
    timeline.resize(1000, 220)
    timeline._drag, timeline._grab = "start", 0.0
    timeline._move_handle(1000.0)
    check(timeline.end - timeline.start >= 0.05,
          f"dragging the in point collapsed the range: {timeline.start}")
    check(timeline.end == 10.0, "dragging the in point moved the out point")
    check(timeline._edge_at(timeline.x_at(timeline.end),
                            timeline.TRACK_TOP + 10) == "end",
          "the out point became unreachable after dragging the in point")
    timeline.set_range(0.0, 10.0)
    timeline._drag, timeline._grab = "end", 0.0
    timeline._move_handle(0.0)
    check(timeline.end - timeline.start >= 0.05,
          f"dragging the out point collapsed the range: {timeline.end}")
    check(timeline.start == 0.0, "dragging the out point moved the in point")
    timeline.close()
    timeline.deleteLater()
    app.processEvents()


def test_short_clip_can_zoom(root):
    timeline = studio.TrimTimeline(1.0)
    timeline.resize(801, 200)
    fit = timeline.pps()
    check(fit > 400.0, f"test clip already fits below the old cap: {fit}")
    timeline.set_zoom(0.5)
    half = timeline.pps()
    check(half > fit, f"zooming a short clip did nothing: {fit} -> {half}")
    timeline.set_zoom(1.0)
    check(timeline.pps() > half, "short clip zoom did not increase")
    timeline.close()
    timeline.deleteLater()
    app.processEvents()

def test_timeline_keep_without_split(root):
    timeline = studio.TrimTimeline(10.0)
    seen = []
    timeline.changed.connect(lambda a, b: seen.append((a, b)))
    timeline.keep("left")
    check(timeline.start == 0.0 and timeline.end == 10.0,
          "keep changed a range that was not split")
    check(not seen, "keep emitted a change without a split")

def test_timeline_commit_without_split(root):
    timeline = studio.TrimTimeline(10.0)
    seen = []
    timeline.changed.connect(lambda a, b: seen.append((a, b)))
    timeline.commit_side()
    check(timeline.split_at is None and not seen,
          "committing without a split did something")

def test_timeline_clear_without_split(root):
    timeline = studio.TrimTimeline(10.0)
    seen = []
    timeline.changed.connect(lambda a, b: seen.append((a, b)))
    timeline.clear_split()
    check(timeline.start == 0.0 and timeline.end == 10.0,
          "clearing an absent split changed the range")
    check(not seen, "clearing an absent split emitted a change")

def test_preview_loader_drops_superseded_frame(root):
    started = threading.Event()
    release = threading.Event()
    frames, calls = [], []

    def fake_extract(path, seconds, width):
        calls.append(seconds)
        if seconds == 1.0:
            started.set()
            release.wait(2)
        return QImage(8, 8, QImage.Format_RGB32)

    original = studio.extract_frame
    studio.extract_frame = fake_extract
    loader = studio._PreviewLoader(Path("preview.mp4"))
    loader.frame_ready.connect(lambda seconds, image: frames.append(seconds))
    try:
        loader.request(1.0)
        check(started.wait(1), "preview worker never started")
        loader.request(2.0)
        release.set()
        check(wait_for(lambda: frames, 2), f"no preview frame: {frames!r}")
        app.processEvents()
        check(frames == [2.0], f"a stale preview frame was shown: {frames!r}")
        check(calls == [1.0, 2.0], f"preview requests {calls!r}")
    finally:
        release.set()
        loader.stop()
        studio.extract_frame = original


def test_preview_canvas_clears_image(root):
    canvas = studio.PreviewCanvas()
    canvas.resize(120, 60)
    canvas.set_image(None)
    blank = canvas.grab().toImage()
    check(not blank.isNull(), "an empty preview did not paint")
    check(blank.pixelColor(10, 10).lightness() == 0,
          "an empty preview was not black")
    canvas.set_image(QImage(20, 10, QImage.Format_RGB32))
    check(not canvas.grab().isNull(), "a preview image did not paint")

def test_cached_thumbnail_missing_source(root):
    missing = root / "gone-thumb.mp4"
    check(studio.cached_thumbnail(missing) is None,
          "a missing clip got a cached thumbnail")

def test_cache_names_missing_source(root):
    missing = root / "gone-cache.mp4"
    check(studio._cache_names(missing) == (),
          "a missing clip got cache names")

def test_prune_thumb_cache_without_cache_dir(root):
    original = (studio.THUMB_DIR, studio.CAPTURE_DIRS)
    studio.THUMB_DIR = root / "absent-thumb-cache"
    studio.CAPTURE_DIRS = ()
    try:
        studio.prune_thumb_cache()
    finally:
        studio.THUMB_DIR, studio.CAPTURE_DIRS = original

def test_load_strip_too_narrow_sheet(root):
    clip = root / "thin-strip.mp4"
    clip.write_bytes(b"x")
    dest = studio.strip_cache_path(clip)
    check(dest is not None, "a real clip got no strip cache path")
    studio.THUMB_DIR.mkdir(parents=True, exist_ok=True)
    sheet = QImage(1, 1, QImage.Format_RGB32)
    sheet.fill(0x2a3340)
    check(sheet.save(str(dest)), "could not write a thin strip")
    try:
        check(studio.load_strip(clip) == [],
              "a too-narrow strip produced frames")
    finally:
        dest.unlink(missing_ok=True)

def test_build_strip_zero_duration(root):
    clip = root / "zero-duration.mp4"
    clip.write_bytes(b"x")
    check(studio.build_strip(clip, duration_fn=lambda path: 0.0,
                             size_fn=lambda path: (1920, 1080)) is None,
          "a zero-length clip got a filmstrip")

def test_build_strip_zero_size(root):
    clip = root / "zero-size.mp4"
    clip.write_bytes(b"x")
    check(studio.build_strip(clip, duration_fn=lambda path: 10.0,
                             size_fn=lambda path: (0, 0)) is None,
          "a clip without a picture got a filmstrip")

def test_build_strip_survives_blocked_cache_dir(root):
    clip = root / "blocked-strip-dir.mp4"
    clip.write_bytes(b"x")
    blocked = root / "not-a-strip-cache"
    blocked.write_bytes(b"x")
    frames = [QImage(studio.STRIP_WIDTH, 90, QImage.Format_RGB32)
              for _ in range(studio.STRIP_FRAMES)]
    original = (studio.THUMB_DIR, studio.extract_frames)
    studio.THUMB_DIR = blocked / "cache"
    studio.extract_frames = lambda path, times, width: frames
    try:
        got = studio.build_strip(clip, duration_fn=lambda path: 10.0,
                                 size_fn=lambda path: (640, 360))
    finally:
        studio.THUMB_DIR, studio.extract_frames = original
    check(got is None,
          f"a blocked filmstrip cache directory returned {got!r}")


def test_build_strip_survives_unlinkable_part(root):
    clip = root / "blocked-strip-part.mp4"
    clip.write_bytes(b"x")
    frames = [QImage(studio.STRIP_WIDTH, 90, QImage.Format_RGB32)
              for _ in range(studio.STRIP_FRAMES)]
    original = (studio.THUMB_DIR, studio.extract_frames)
    studio.THUMB_DIR = root / "strip-part-cache"
    studio.extract_frames = lambda path, times, width: frames
    part = studio.strip_cache_path(clip).with_suffix(".part.png")
    part.mkdir(parents=True)
    try:
        got = studio.build_strip(clip, duration_fn=lambda path: 10.0,
                                 size_fn=lambda path: (640, 360))
    finally:
        studio.THUMB_DIR, studio.extract_frames = original
        part.rmdir()
    check(got is None,
          f"an unlinkable filmstrip part returned {got!r}")

def test_replay_seconds_override(root):
    import recorder
    original = recorder.REPLAY_SECONDS_OVERRIDE
    recorder.REPLAY_SECONDS_OVERRIDE = 120
    try:
        check(recorder._replay_seconds() == 120,
              "the replay override was ignored")
    finally:
        recorder.REPLAY_SECONDS_OVERRIDE = original

def test_save_and_keep_segments(root):
    import recorder
    original = recorder.REPLAY_SECONDS_OVERRIDE
    recorder.REPLAY_SECONDS_OVERRIDE = 120
    try:
        check(recorder._save_segments() == 61,
              "the save segment count is wrong")
        check(recorder._keep_segments() == 66,
              "the kept segment count is wrong")
    finally:
        recorder.REPLAY_SECONDS_OVERRIDE = original

def test_has_room(root):
    import recorder
    original = recorder.shutil.disk_usage
    try:
        recorder.shutil.disk_usage = lambda folder: SimpleNamespace(free=10)
        check(recorder._has_room(root, 10), "exact free space was refused")
        check(not recorder._has_room(root, 11), "a full disk was allowed")

        def unknown(folder):
            raise OSError("no disk stats")

        recorder.shutil.disk_usage = unknown
        check(recorder._has_room(root, 10),
              "unknown free space blocked a save")
    finally:
        recorder.shutil.disk_usage = original

def test_manual_end_time_without_start(root):
    import recorder
    clip = root / "manual-clip.mp4"
    clip.write_bytes(b"x")
    os.utime(clip, (100.0, 100.0))
    end = recorder._manual_end_time(clip, 5.0, 0.0)
    check(abs(end - (100.0 + recorder.MANUAL_START_LAG)) < 0.01,
          f"manual end used the wrong clock: {end}")

def test_manual_end_time_with_start(root):
    import recorder
    clip = root / "started-clip.mp4"
    clip.write_bytes(b"x")
    end = recorder._manual_end_time(clip, 4.0, 100.0)
    check(abs(end - (104.0 + recorder.MANUAL_START_LAG)) < 0.01,
          f"a started clip ended at the wrong time: {end}")

def test_bitrate_settled_respects_stop(root):
    import recorder
    original_rate = recorder._video_bitrate
    recorder._video_bitrate = lambda: 80
    recorder._buffer_stop.set()
    try:
        check(recorder._bitrate_settled(50, wait=5) is None,
              "a stopping buffer accepted a new bitrate")
    finally:
        recorder._buffer_stop.clear()
        recorder._video_bitrate = original_rate

def test_quit_waits_for_screenshot(root):
    import recorder
    folder = root / "quit-shot"
    folder.mkdir()
    original = (recorder.SHOT_DIR, recorder.subprocess.run, recorder._notify,
                recorder._log, recorder._shot_lock, recorder._quitting,
                recorder._recording, recorder._lock, recorder._icon,
                recorder._buffer_stop_all, recorder._wait_for_save)
    started, release, calls = threading.Event(), threading.Event(), []

    def run(*args, **kwargs):
        calls.append(True)
        started.set()
        release.wait(5)
        return SimpleNamespace(returncode=1)

    class Icon:
        stopped = False

        def stop(self):
            self.stopped = True

    icon = Icon()
    recorder.SHOT_DIR = folder
    recorder.subprocess.run = run
    recorder._notify = lambda text: None
    recorder._log = lambda text: None
    recorder._shot_lock = threading.Lock()
    recorder._quitting = False
    recorder._recording = False
    recorder._lock = threading.Lock()
    recorder._icon = icon
    recorder._buffer_stop_all = lambda: None
    recorder._wait_for_save = lambda: None
    first = threading.Thread(target=recorder._take_screenshot, daemon=True)
    quitter = threading.Thread(target=recorder._quit, daemon=True)
    try:
        first.start()
        check(started.wait(2), "the screenshot did not start")
        quitter.start()
        deadline = time.monotonic() + 1
        while not recorder._quitting and time.monotonic() < deadline:
            time.sleep(0.01)
        check(recorder._quitting, "quit did not start")
        quitter.join(0.2)
        check(quitter.is_alive(), "quit returned while a screenshot was running")
        check(not icon.stopped, "quit stopped the tray mid-screenshot")
        release.set()
        first.join(5)
        quitter.join(5)
        check(not quitter.is_alive(), "quit did not finish after the screenshot")
        check(icon.stopped, "quit did not stop the tray")
        before = list(calls)
        recorder._take_screenshot()
        check(calls == before, "a screenshot started after quit")
    finally:
        release.set()
        first.join(5)
        quitter.join(5)
        (recorder.SHOT_DIR, recorder.subprocess.run, recorder._notify,
         recorder._log, recorder._shot_lock, recorder._quitting,
         recorder._recording, recorder._lock, recorder._icon,
         recorder._buffer_stop_all, recorder._wait_for_save) = original


def test_buffer_start_reports_blocked_folder(root):
    import recorder
    folder = root / "blocked-buffer"
    folder.mkdir()
    blocked = folder / "not-a-folder"
    blocked.write_text("x")
    original = (recorder.BUFFER_DIR, recorder._notify, recorder._log,
                recorder._buffer_on, recorder._quitting, recorder._save_lock,
                recorder._buffer_thread, recorder._buf_audio_thread,
                recorder._mic_thread)
    notices, logs = [], []
    recorder.BUFFER_DIR = blocked
    recorder._notify = notices.append
    recorder._log = logs.append
    recorder._buffer_on = False
    recorder._quitting = False
    recorder._save_lock = threading.Lock()
    recorder._buffer_thread = None
    recorder._buf_audio_thread = None
    recorder._mic_thread = None
    try:
        check(recorder._buffer_start() is False,
              "blocked buffer folder reported the buffer started")
        check(any("did not start" in line for line in logs),
              f"blocked buffer folder was not logged: {logs!r}")
        notices.clear()
        recorder._toggle_buffer()
        check(any("could not start" in n for n in notices),
              f"blocked buffer folder gave no notice: {notices!r}")
        check(not any("still stopping" in n for n in notices),
              f"blocked buffer folder blamed a stop: {notices!r}")
        check(not recorder._buffer_on,
              "blocked buffer folder marked the buffer on")
    finally:
        (recorder.BUFFER_DIR, recorder._notify, recorder._log,
         recorder._buffer_on, recorder._quitting, recorder._save_lock,
         recorder._buffer_thread, recorder._buf_audio_thread,
         recorder._mic_thread) = original


def test_buffer_start_is_serialized(root):
    import recorder
    folder = root / "buffer-start-race"
    folder.mkdir()
    entered_lock = threading.Lock()
    entered = []
    second_entered = threading.Event()
    started = []
    release = threading.Event()

    class Dir:
        def mkdir(self, *args, **kwargs):
            with entered_lock:
                entered.append(True)
                first = len(entered) == 1
                if not first:
                    second_entered.set()
            folder.mkdir(*args, **kwargs)
            if first:
                second_entered.wait(0.5)

        def iterdir(self):
            return folder.iterdir()

    def target(kind):
        started.append((kind, threading.current_thread()))
        release.wait(3)

    original = (recorder.BUFFER_DIR, recorder._buffer_supervisor,
                recorder._buffer_audio_loop, recorder._mic_loop,
                recorder._buffer_on, recorder._buffer_thread,
                recorder._buf_audio_thread, recorder._mic_thread,
                recorder._quitting, recorder._save_lock, recorder._buffer_lock,
                recorder._log, recorder._notify, recorder._buffer_stop.is_set(),
                recorder._buf_audio_stop.is_set(), recorder._mic_stop.is_set(),
                list(recorder._buffer_cuts))
    logs = []
    recorder.BUFFER_DIR = Dir()
    recorder._buffer_supervisor = lambda: target("video")
    recorder._buffer_audio_loop = lambda: target("audio")
    recorder._mic_loop = lambda: target("mic")
    recorder._buffer_on = False
    recorder._buffer_thread = None
    recorder._buf_audio_thread = None
    recorder._mic_thread = None
    recorder._quitting = False
    recorder._save_lock = threading.Lock()
    recorder._buffer_lock = threading.Lock()
    recorder._log = logs.append
    recorder._notify = lambda text: None
    go = threading.Event()
    results = []

    def call():
        go.wait(2)
        results.append(recorder._buffer_start())

    workers = [threading.Thread(target=call, daemon=True) for _ in range(2)]
    try:
        for worker in workers:
            worker.start()
        go.set()
        for worker in workers:
            worker.join(5)
        check(all(not worker.is_alive() for worker in workers),
              "parallel buffer starts hung")
        deadline = time.monotonic() + 2
        last = -1
        stable_since = time.monotonic()
        while time.monotonic() < deadline:
            count = len(started)
            if count != last:
                last = count
                stable_since = time.monotonic()
            elif time.monotonic() - stable_since >= 0.1:
                break
            time.sleep(0.01)
        kinds = sorted(kind for kind, _ in started)
        check(kinds == ["audio", "mic", "video"],
              f"parallel buffer starts launched extra threads: {kinds!r}")
        check(results.count(True) == 1,
              f"both buffer starts reported success: {results!r}")
        check(logs.count("replay buffer started") == 1,
              f"buffer logged more than one start: {logs!r}")
        check(recorder._buffer_on, "buffer did not stay on")
    finally:
        release.set()
        for _, thread in list(started):
            thread.join(2)
        (recorder.BUFFER_DIR, recorder._buffer_supervisor,
         recorder._buffer_audio_loop, recorder._mic_loop,
         recorder._buffer_on, recorder._buffer_thread,
         recorder._buf_audio_thread, recorder._mic_thread,
         recorder._quitting, recorder._save_lock, recorder._buffer_lock,
         recorder._log, recorder._notify) = original[:13]
        for event, was_set in ((recorder._buffer_stop, original[13]),
                               (recorder._buf_audio_stop, original[14]),
                               (recorder._mic_stop, original[15])):
            event.set() if was_set else event.clear()
        recorder._buffer_cuts[:] = original[16]


def test_stop_survives_temp_file_stat_race(root):
    import recorder
    video = root / "stop-stat-video.mkv"
    video.write_bytes(b"raw video")
    final_saved = root / "stop-stat-saved.mp4"
    final_empty = root / "stop-stat-empty.mp4"
    notices, logs = [], []

    class Vanished:
        def exists(self):
            return True

        def stat(self):
            raise OSError("file vanished")

        def unlink(self, missing_ok=False):
            pass

    original = (recorder._proc, recorder._recording, recorder._wav,
                recorder._audio_ok, recorder._audio_thread,
                recorder._mic_manual, recorder._manual_segments,
                recorder._manual_first, recorder._manual_video_keep,
                recorder._manual_audio_keep, recorder._video, recorder._final,
                recorder._video_started, recorder._audio_from_buffer,
                recorder._mic_from_buffer, recorder._icon, recorder._notify,
                recorder._log, recorder.subprocess.run,
                recorder._audio_stop.is_set())
    recorder._notify = notices.append
    recorder._log = logs.append

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"muxed")
        return SimpleNamespace(returncode=0)

    recorder.subprocess.run = fake_run

    def reset():
        recorder._proc = None
        recorder._recording = True
        recorder._wav = None
        recorder._audio_ok = False
        recorder._audio_thread = None
        recorder._mic_manual = False
        recorder._manual_segments = None
        recorder._manual_first = None
        recorder._manual_video_keep = False
        recorder._manual_audio_keep = False
        recorder._video_started = 0.0
        recorder._audio_from_buffer = False
        recorder._mic_from_buffer = False
        recorder._icon = None
        recorder._video = Vanished()
        recorder._final = final_empty

    try:
        reset()
        try:
            recorder._stop_locked()
        except OSError as e:
            raise AssertionError(f"stop crashed on a vanished video: {e!r}")
        check("Nothing recorded - see recorder.log" in notices,
              f"vanished video gave no notice: {notices!r}")
        reset()
        recorder._video = video
        recorder._final = final_saved
        recorder._wav = Vanished()
        notices.clear()
        try:
            recorder._stop_locked()
        except OSError as e:
            raise AssertionError(f"stop crashed on a vanished wav: {e!r}")
        check(any("Saved" in n for n in notices),
              f"vanished wav prevented saving the video: {notices!r}")
        check(final_saved.exists(), "video-only save did not produce the clip")
    finally:
        (recorder._proc, recorder._recording, recorder._wav,
         recorder._audio_ok, recorder._audio_thread, recorder._mic_manual,
         recorder._manual_segments, recorder._manual_first,
         recorder._manual_video_keep, recorder._manual_audio_keep,
         recorder._video, recorder._final, recorder._video_started,
         recorder._audio_from_buffer, recorder._mic_from_buffer,
         recorder._icon, recorder._notify, recorder._log,
         recorder.subprocess.run) = original[:19]
        if original[19]:
            recorder._audio_stop.set()
        else:
            recorder._audio_stop.clear()


def test_replay_save_recreates_replay_folder(root):
    import recorder
    replay = root / "missing-replay-folder"
    seg = root / "replay-missing-folder.mkv"
    seg.write_bytes(b"segment")
    old = time.time() - 5
    os.utime(seg, (old, old))
    notices = []

    def mux(chosen, listfile, part):
        if not part.parent.is_dir():
            return 0
        part.write_bytes(b"muxed")
        return 10.0

    original = (recorder._closed_segments, recorder._mux_buffer_segments,
                recorder._log, recorder._notify, recorder.REPLAY_DIR,
                recorder.BUFFER_DIR, recorder.OUT_DIR, recorder._buffer_on,
                recorder._quitting, recorder._save_lock)
    recorder._closed_segments = lambda: [seg]
    recorder._mux_buffer_segments = mux
    recorder._log = lambda text: None
    recorder._notify = notices.append
    recorder.REPLAY_DIR = replay
    recorder.BUFFER_DIR = root
    recorder.OUT_DIR = root
    recorder._buffer_on = True
    recorder._quitting = False
    recorder._save_lock = threading.Lock()
    try:
        recorder._save_replay()
    finally:
        (recorder._closed_segments, recorder._mux_buffer_segments,
         recorder._log, recorder._notify, recorder.REPLAY_DIR,
         recorder.BUFFER_DIR, recorder.OUT_DIR, recorder._buffer_on,
         recorder._quitting, recorder._save_lock) = original
    saved = list(replay.glob("*_replay.mp4"))
    check(replay.is_dir(),
          "a missing Replay Buffer folder was not recreated")
    check(len(saved) == 1 and saved[0].read_bytes() == b"muxed",
          f"a replay was not saved into the recreated folder: {saved!r}")
    check(any(text.startswith("Saved") for text in notices),
          f"no replay saved notice: {notices!r}")


def test_stop_recreates_record_folder(root):
    import recorder
    video = root / "stop-missing-dir.mkv"
    video.write_bytes(b"raw video")
    records = root / "missing-recordings"
    final = records / "clip.mp4"
    notices = []

    def fake_run(cmd, **kwargs):
        dest = Path(cmd[-1])
        if not dest.parent.is_dir():
            return SimpleNamespace(returncode=1)
        dest.write_bytes(b"muxed")
        return SimpleNamespace(returncode=0)

    original = (recorder._proc, recorder._recording, recorder._wav,
                recorder._audio_ok, recorder._audio_thread,
                recorder._mic_manual, recorder._manual_segments,
                recorder._manual_first, recorder._manual_video_keep,
                recorder._manual_audio_keep, recorder._video, recorder._final,
                recorder._video_started, recorder._audio_from_buffer,
                recorder._mic_from_buffer, recorder._icon, recorder._notify,
                recorder._log, recorder.subprocess.run,
                recorder._audio_stop.is_set(), recorder.RECORD_DIR)
    recorder._proc = None
    recorder._recording = True
    recorder._wav = None
    recorder._audio_ok = False
    recorder._audio_thread = None
    recorder._mic_manual = False
    recorder._manual_segments = None
    recorder._manual_first = None
    recorder._manual_video_keep = False
    recorder._manual_audio_keep = False
    recorder._video = video
    recorder._final = final
    recorder._video_started = 0.0
    recorder._audio_from_buffer = False
    recorder._mic_from_buffer = False
    recorder._icon = None
    recorder._notify = notices.append
    recorder._log = lambda text: None
    recorder.subprocess.run = fake_run
    recorder.RECORD_DIR = records
    try:
        recorder._stop_locked()
    finally:
        (recorder._proc, recorder._recording, recorder._wav,
         recorder._audio_ok, recorder._audio_thread, recorder._mic_manual,
         recorder._manual_segments, recorder._manual_first,
         recorder._manual_video_keep, recorder._manual_audio_keep,
         recorder._video, recorder._final, recorder._video_started,
         recorder._audio_from_buffer, recorder._mic_from_buffer,
         recorder._icon, recorder._notify, recorder._log,
         recorder.subprocess.run) = original[:19]
        if original[19]:
            recorder._audio_stop.set()
        else:
            recorder._audio_stop.clear()
        recorder.RECORD_DIR = original[20]
    check(records.is_dir(),
          "a missing Recordings folder was not recreated on stop")
    check(final.exists() and final.read_bytes() == b"muxed",
          f"the clip was not saved into the recreated folder: {final}")
    check(any(text.startswith("Saved") for text in notices),
          f"no saved notice: {notices!r}")


def test_studio_starts_with_blocked_capture_folder(root):
    base = root / "studio-blocked-folder"
    base.mkdir()
    saved = {key: getattr(studio, key) for key in (
        "OUT_DIR", "SHOT_DIR", "REPLAY_DIR", "RECORD_DIR", "LEGACY_DIR",
        "CAPTURE_DIRS", "THUMB_DIR", "BUFFER_DIR", "QSettings")}
    out = base / "out"
    shot, replay, record = (out / "Screenshots", out / "Replay Buffer",
                            out / "Recordings")
    legacy = base / "legacy"
    record.parent.mkdir(parents=True)
    record.write_text("not a folder")
    ini = base / "prefs.ini"
    real_settings = saved["QSettings"]
    studio.OUT_DIR = out
    studio.SHOT_DIR, studio.REPLAY_DIR, studio.RECORD_DIR = shot, replay, record
    studio.LEGACY_DIR = legacy
    studio.CAPTURE_DIRS = (shot, replay, record, legacy)
    studio.THUMB_DIR = base / "thumbs"
    studio.BUFFER_DIR = base / "buffer"
    studio.QSettings = lambda *args: real_settings(str(ini),
                                                    real_settings.IniFormat)
    win = None
    try:
        try:
            win = studio.Studio()
        except OSError as e:
            raise AssertionError(
                f"Studio crashed with a blocked capture folder: {e!r}")
        check(shot.is_dir() and replay.is_dir(),
              "Studio did not create the other capture folders")
        check(win.clips() == [],
              f"blocked folder produced unexpected clips: {win.clips()!r}")
    finally:
        if win is not None:
            win.timer.stop()
            win.close()
            win.deleteLater()
            app.processEvents()
        for key, value in saved.items():
            setattr(studio, key, value)


def test_replay_save_survives_unlinkable_listfile(root):
    import recorder
    replay = root / "replay-cleanup"
    replay.mkdir()
    seg = root / "replay-cleanup.mkv"
    seg.write_bytes(b"segment")
    old = time.time() - 5
    os.utime(seg, (old, old))
    notices, parts = [], []

    def mux(chosen, listfile, part):
        parts.append(part)
        part.write_bytes(b"partial")
        listfile.mkdir()
        (listfile / "locked.txt").write_text("held")
        return 0

    original = (recorder._closed_segments, recorder._mux_buffer_segments,
                recorder._log, recorder._notify, recorder.REPLAY_DIR,
                recorder.BUFFER_DIR, recorder.OUT_DIR, recorder._buffer_on,
                recorder._quitting, recorder._save_lock)
    recorder._closed_segments = lambda: [seg]
    recorder._mux_buffer_segments = mux
    recorder._log = lambda text: None
    recorder._notify = notices.append
    recorder.REPLAY_DIR = replay
    recorder.BUFFER_DIR = root
    recorder.OUT_DIR = root
    recorder._buffer_on = True
    recorder._quitting = False
    recorder._save_lock = threading.Lock()
    try:
        try:
            recorder._save_replay()
        except OSError as e:
            raise AssertionError(
                f"an unlinkable list file escaped the replay save: {e!r}")
    finally:
        (recorder._closed_segments, recorder._mux_buffer_segments,
         recorder._log, recorder._notify, recorder.REPLAY_DIR,
         recorder.BUFFER_DIR, recorder.OUT_DIR, recorder._buffer_on,
         recorder._quitting, recorder._save_lock) = original
    check(parts and not parts[0].exists(),
          "a failed replay left its .part.mp4 behind")
    check(any("Replay save failed" in n for n in notices),
          f"no failed replay notice: {notices!r}")
    check(not recorder._save_lock.locked(),
          "an unlinkable list file kept the save lock")


def test_import_survives_blocked_capture_folder(root):
    base = root / "import-blocked"
    profile = base / "profile"
    appdata = base / "appdata"
    blocked = profile / "Videos" / "Fragloop" / "Recordings"
    blocked.parent.mkdir(parents=True)
    blocked.write_text("not a folder")
    appdata.mkdir(parents=True)
    env = os.environ.copy()
    env["USERPROFILE"] = str(profile)
    env["LOCALAPPDATA"] = str(appdata)
    result = subprocess.run(
        [sys.executable, "-c", "import recorder"],
        cwd=str(Path(__file__).resolve().parent), env=env,
        capture_output=True, text=True, timeout=60)
    check(result.returncode == 0,
          f"importing recorder crashed with a blocked folder: "
          f"{result.stderr!r}")
    check((profile / "Videos" / "Fragloop" / "Screenshots").is_dir(),
          "the other capture folders were not created")


def test_buffer_supervisor_waits_after_kill(root):
    import recorder
    events = []

    class FakeProc:
        def __init__(self):
            self.terminated = False
            self.killed = False
            self.returncode = None

        def poll(self):
            if not self.terminated:
                recorder._buffer_stop.set()
            return None

        def terminate(self):
            self.terminated = True
            events.append("terminate")

        def kill(self):
            self.killed = True
            events.append("kill")

        def wait(self, timeout=None):
            events.append(("wait", timeout))
            if not self.killed:
                raise subprocess.TimeoutExpired("ffmpeg", timeout)
            return -9

    folder = root / "supervisor-kill"
    folder.mkdir()
    fake = FakeProc()
    original = (recorder.BUFFER_DIR, recorder.subprocess.Popen,
                recorder._buffer_stop.is_set(), recorder._buffer_proc,
                recorder._encoder, recorder._capture_fps,
                recorder._video_bitrate, recorder._capture_filter,
                recorder._video_args, recorder._keyframe_args,
                recorder._log)
    recorder.BUFFER_DIR = folder
    recorder.subprocess.Popen = lambda *args, **kwargs: fake
    recorder._buffer_stop.clear()
    recorder._buffer_proc = None
    recorder._encoder = lambda: "libx265"
    recorder._capture_fps = lambda encoder: 60
    recorder._video_bitrate = lambda: 80
    recorder._capture_filter = lambda encoder: []
    recorder._video_args = lambda mbps, encoder: []
    recorder._keyframe_args = lambda fps, seg, encoder: []
    recorder._log = lambda text: None
    try:
        try:
            recorder._buffer_supervisor()
        except Exception as e:
            raise AssertionError(f"supervisor failed on kill timeout: {e!r}")
    finally:
        (recorder.BUFFER_DIR, recorder.subprocess.Popen,
         recorder._buffer_proc, recorder._encoder, recorder._capture_fps,
         recorder._video_bitrate, recorder._capture_filter,
         recorder._video_args, recorder._keyframe_args, recorder._log) = (
            original[0], original[1], original[3], original[4], original[5],
            original[6], original[7], original[8], original[9], original[10])
        if original[2]:
            recorder._buffer_stop.set()
        else:
            recorder._buffer_stop.clear()
    check(events.count("kill") == 1, f"expected one kill: {events!r}")
    kill_at = events.index("kill")
    waited = any(isinstance(e, tuple) and e[0] == "wait"
                 for e in events[kill_at + 1:])
    check(waited, f"the killed ffmpeg was not waited for: {events!r}")


def test_buffer_supervisor_retries_after_repeated_failures(root):
    import recorder

    class FakeProc:
        returncode = 1

        def poll(self):
            return 1

    class FakeStop:
        def __init__(self):
            self.set_flag = False
            self.waits = []

        def is_set(self):
            return self.set_flag

        def set(self):
            self.set_flag = True

        def clear(self):
            self.set_flag = False

        def wait(self, timeout=None):
            self.waits.append(timeout)
            if len(self.waits) >= 7:
                self.set_flag = True
            return self.set_flag

    folder = root / "supervisor-retry"
    folder.mkdir(exist_ok=True)
    fake_stop = FakeStop()
    starts, notices, failures = [], [], []
    original = (
        recorder.BUFFER_DIR, recorder._buffer_stop, recorder.subprocess.Popen,
        recorder._buffer_proc, recorder._encoder, recorder._capture_fps,
        recorder._video_bitrate, recorder._capture_filter,
        recorder._video_args, recorder._keyframe_args, recorder._log,
        recorder._notify, recorder._prune_buffer, recorder._audio_marks,
        recorder._buffer_fail)

    def popen(*args, **kwargs):
        starts.append(1)
        return FakeProc()

    recorder.BUFFER_DIR = folder
    recorder._buffer_stop = fake_stop
    recorder.subprocess.Popen = popen
    recorder._buffer_proc = None
    recorder._encoder = lambda: "libx265"
    recorder._capture_fps = lambda encoder: 60
    recorder._video_bitrate = lambda: 80
    recorder._capture_filter = lambda encoder: []
    recorder._video_args = lambda mbps, encoder: []
    recorder._keyframe_args = lambda fps, seg, encoder: []
    recorder._log = lambda text: None
    recorder._notify = notices.append
    recorder._prune_buffer = lambda: None
    recorder._audio_marks = lambda: {}
    recorder._buffer_fail = lambda *args: failures.append(args)
    try:
        recorder._buffer_supervisor()
    finally:
        (recorder.BUFFER_DIR, recorder._buffer_stop,
         recorder.subprocess.Popen, recorder._buffer_proc,
         recorder._encoder, recorder._capture_fps, recorder._video_bitrate,
         recorder._capture_filter, recorder._video_args,
         recorder._keyframe_args, recorder._log, recorder._notify,
         recorder._prune_buffer, recorder._audio_marks,
         recorder._buffer_fail) = original
    check(len(starts) >= 7, f"buffer stopped retrying after {len(starts)} starts")
    check(not failures, f"transient ffmpeg exits stopped the buffer: {failures!r}")
    check(fake_stop.waits and max(fake_stop.waits) <= 15,
          f"retry backoff was not capped: {fake_stop.waits!r}")
    check(any("retrying automatically" in n for n in notices),
          f"repeated exits were not reported: {notices!r}")


def test_buffer_start_bails_when_audio_thread_lingers(root):
    import recorder
    started = []

    class StuckThread:
        def __init__(self):
            self.joins = []

        def is_alive(self):
            return True

        def join(self, timeout=None):
            self.joins.append(timeout)

    stuck = StuckThread()
    original = (recorder.BUFFER_DIR, recorder._buffer_supervisor,
                recorder._buffer_audio_loop, recorder._mic_loop,
                recorder._buffer_on, recorder._buffer_thread,
                recorder._buf_audio_thread, recorder._mic_thread,
                recorder._quitting, recorder._save_lock, recorder._buffer_lock,
                recorder._log, recorder._notify, recorder._buffer_stop.is_set(),
                recorder._buf_audio_stop.is_set(), recorder._mic_stop.is_set(),
                list(recorder._buffer_cuts))
    recorder.BUFFER_DIR = root / "buffer-linger"
    recorder._buffer_supervisor = lambda: started.append("video")
    recorder._buffer_audio_loop = lambda: started.append("audio")
    recorder._mic_loop = lambda: started.append("mic")
    recorder._buffer_on = False
    recorder._buffer_thread = None
    recorder._buf_audio_thread = stuck
    recorder._mic_thread = None
    recorder._quitting = False
    recorder._save_lock = threading.Lock()
    recorder._buffer_lock = threading.Lock()
    recorder._log = lambda text: None
    recorder._notify = lambda text: None
    try:
        ok = recorder._buffer_start_locked()
        check(not ok,
              "buffer restarted while its audio thread was still alive")
        check(not started,
              f"buffer launched duplicate capture threads: {started!r}")
        check(not recorder._buffer_on,
              "buffer marked on beside a lingering audio thread")
        check(stuck.joins, "the lingering audio thread was not awaited")
    finally:
        (recorder.BUFFER_DIR, recorder._buffer_supervisor,
         recorder._buffer_audio_loop, recorder._mic_loop,
         recorder._buffer_on, recorder._buffer_thread,
         recorder._buf_audio_thread, recorder._mic_thread,
         recorder._quitting, recorder._save_lock, recorder._buffer_lock,
         recorder._log, recorder._notify) = original[:13]
        for event, was_set in ((recorder._buffer_stop, original[13]),
                               (recorder._buf_audio_stop, original[14]),
                               (recorder._mic_stop, original[15])):
            event.set() if was_set else event.clear()
        recorder._buffer_cuts[:] = original[16]


def test_stop_survives_video_stat_loss_after_has_video(root):
    import recorder
    final = root / "stat-loss.mp4"
    notices, logs = [], []

    class VanishingVideo:
        def __init__(self):
            self.calls = 0
            self.unlinked = False

        def exists(self):
            return True

        def stat(self):
            self.calls += 1
            if self.calls == 1:
                return SimpleNamespace(st_size=10, st_mtime=123.0)
            raise OSError("video vanished between checks")

        def unlink(self, missing_ok=False):
            self.unlinked = True

        def __str__(self):
            return str(root / "stat-loss.video.mkv")

    video = VanishingVideo()

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"muxed")
        return SimpleNamespace(returncode=0)

    original = (recorder._proc, recorder._recording, recorder._wav,
                recorder._audio_ok, recorder._audio_thread,
                recorder._mic_manual, recorder._mic_thread,
                recorder._manual_segments, recorder._manual_first,
                recorder._manual_video_keep, recorder._manual_audio_keep,
                recorder._video, recorder._final, recorder._video_started,
                recorder._audio_from_buffer, recorder._mic_from_buffer,
                recorder._icon, recorder._notify, recorder._log,
                recorder.subprocess.run, recorder._probe_duration,
                recorder._buffer_audio_tail, recorder.RECORD_DIR,
                recorder.BUFFER_DIR, recorder._audio_stop.is_set())
    recorder._proc = None
    recorder._recording = True
    recorder._wav = None
    recorder._audio_ok = False
    recorder._audio_thread = None
    recorder._mic_manual = False
    recorder._mic_thread = None
    recorder._manual_segments = None
    recorder._manual_first = None
    recorder._manual_video_keep = False
    recorder._manual_audio_keep = True
    recorder._video = video
    recorder._final = final
    recorder._video_started = 0.0
    recorder._audio_from_buffer = True
    recorder._mic_from_buffer = False
    recorder._icon = None
    recorder._notify = notices.append
    recorder._log = logs.append
    recorder.subprocess.run = fake_run
    recorder._probe_duration = lambda path: 10.0
    recorder._buffer_audio_tail = (
        lambda dur, end, manual=False, cuts=(): None)
    recorder.RECORD_DIR = root
    recorder.BUFFER_DIR = root
    try:
        try:
            recorder._stop_locked()
        except OSError as e:
            raise AssertionError(
                f"a vanished video stat aborted the stop: {e!r}")
    finally:
        (recorder._proc, recorder._recording, recorder._wav,
         recorder._audio_ok, recorder._audio_thread, recorder._mic_manual,
         recorder._mic_thread, recorder._manual_segments,
         recorder._manual_first, recorder._manual_video_keep,
         recorder._manual_audio_keep, recorder._video, recorder._final,
         recorder._video_started, recorder._audio_from_buffer,
         recorder._mic_from_buffer, recorder._icon, recorder._notify,
         recorder._log, recorder.subprocess.run, recorder._probe_duration,
         recorder._buffer_audio_tail, recorder.RECORD_DIR,
         recorder.BUFFER_DIR) = original[:24]
        if original[24]:
            recorder._audio_stop.set()
        else:
            recorder._audio_stop.clear()
    check(final.read_bytes() == b"muxed",
          "a vanished video stat lost the recording")
    check(video.unlinked, "the raw video was not cleaned up after saving")
    check(not recorder._manual_audio_keep,
          "a vanished video stat left buffer audio pruning disabled")
    check(any("Saved" in text for text in notices),
          f"the saved recording was not reported: {notices!r}")


def test_stop_saves_video_when_audio_tail_fails(root):
    import recorder
    video = root / "tail-fail.video.mkv"
    video.write_bytes(b"raw video")
    final = root / "tail-fail.mp4"
    notices, logs = [], []

    def boom(dur, end, manual=False, cuts=()):
        raise OSError("buffer audio vanished")

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"muxed")
        return SimpleNamespace(returncode=0)

    original = (recorder._proc, recorder._recording, recorder._wav,
                recorder._audio_ok, recorder._audio_thread,
                recorder._mic_manual, recorder._mic_thread,
                recorder._manual_segments, recorder._manual_first,
                recorder._manual_video_keep, recorder._manual_audio_keep,
                recorder._video, recorder._final, recorder._video_started,
                recorder._audio_from_buffer, recorder._mic_from_buffer,
                recorder._icon, recorder._notify, recorder._log,
                recorder.subprocess.run, recorder._probe_duration,
                recorder._buffer_audio_tail, recorder.RECORD_DIR,
                recorder.BUFFER_DIR, recorder._audio_stop.is_set())
    recorder._proc = None
    recorder._recording = True
    recorder._wav = None
    recorder._audio_ok = False
    recorder._audio_thread = None
    recorder._mic_manual = False
    recorder._mic_thread = None
    recorder._manual_segments = None
    recorder._manual_first = None
    recorder._manual_video_keep = False
    recorder._manual_audio_keep = True
    recorder._video = video
    recorder._final = final
    recorder._video_started = 100.0
    recorder._audio_from_buffer = True
    recorder._mic_from_buffer = False
    recorder._icon = None
    recorder._notify = notices.append
    recorder._log = logs.append
    recorder.subprocess.run = fake_run
    recorder._probe_duration = lambda path: 10.0
    recorder._buffer_audio_tail = boom
    recorder.RECORD_DIR = root
    recorder.BUFFER_DIR = root
    try:
        try:
            recorder._stop_locked()
        except OSError as e:
            raise AssertionError(
                f"a failed audio tail aborted the recording stop: {e!r}")
    finally:
        (recorder._proc, recorder._recording, recorder._wav,
         recorder._audio_ok, recorder._audio_thread, recorder._mic_manual,
         recorder._mic_thread, recorder._manual_segments,
         recorder._manual_first, recorder._manual_video_keep,
         recorder._manual_audio_keep, recorder._video, recorder._final,
         recorder._video_started, recorder._audio_from_buffer,
         recorder._mic_from_buffer, recorder._icon, recorder._notify,
         recorder._log, recorder.subprocess.run, recorder._probe_duration,
         recorder._buffer_audio_tail, recorder.RECORD_DIR,
         recorder.BUFFER_DIR) = original[:24]
        if original[24]:
            recorder._audio_stop.set()
        else:
            recorder._audio_stop.clear()
    check(final.read_bytes() == b"muxed",
          "a failed audio tail lost the recorded video")
    check(not video.exists(), "the raw video was left behind")
    check(not recorder._manual_audio_keep,
          "a failed audio tail left buffer audio pruning disabled")
    check(any("Saved" in text for text in notices),
          f"the fallback save was not reported: {notices!r}")
    check(any("audio tail" in text for text in logs),
          f"the audio tail failure was not logged: {logs!r}")


def test_buffer_recording_mux_error_reports_failure(root):
    import recorder
    seg = root / "buf-mux-error.mkv"
    seg.write_bytes(b"segment")
    extra = root / "buf-mux-error2.mkv"
    extra.write_bytes(b"segment")
    final = root / "mux-error-clip.mp4"
    part = final.with_name(final.stem + ".part.mp4")
    listfile = root / f"list_{final.stem}.txt"
    calls = {"closed": 0}

    def closed():
        calls["closed"] += 1
        return [seg] if calls["closed"] == 1 else [seg, extra]

    def boom(chosen, list_name, part_name):
        raise OSError("mux exploded")

    original = (recorder._closed_segments, recorder._mux_buffer_segments,
                recorder._concat_only, recorder._log, recorder._notify,
                recorder._final, recorder._manual_segments,
                recorder._manual_first, recorder.BUFFER_DIR)
    notices, logs = [], []
    recorder._closed_segments = closed
    recorder._mux_buffer_segments = boom
    recorder._concat_only = lambda *args: False
    recorder._log = logs.append
    recorder._notify = notices.append
    recorder._final = final
    recorder._manual_segments = set()
    recorder._manual_first = None
    recorder.BUFFER_DIR = root
    try:
        try:
            recorder._save_buffer_recording()
        except Exception as e:
            raise AssertionError(f"a buffer save error escaped: {e!r}")
    finally:
        (recorder._closed_segments, recorder._mux_buffer_segments,
         recorder._concat_only, recorder._log, recorder._notify,
         recorder._final, recorder._manual_segments,
         recorder._manual_first, recorder.BUFFER_DIR) = original
    check(any("save failed" in text for text in notices),
          f"a failed buffer save gave no failure notice: {notices!r}")
    check(any("recording save failed" in text for text in logs),
          f"a failed buffer save was not logged: {logs!r}")
    check(not listfile.exists(), "a failed buffer save left its list file")
    check(not part.exists(), "a failed buffer save left its part file")
    check(not final.exists(), "a failed buffer save published a clip")


def test_screenshot_survives_stat_race(root):
    import recorder
    shots = root / "shot-stat-race"
    notices = []
    capture = {"done": False, "failed": False}
    real_stat = Path.stat

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"png")
        capture["done"] = True
        return SimpleNamespace(returncode=0)

    def flaky_stat(self, *args, **kwargs):
        if (capture["done"] and not capture["failed"]
                and self.name.endswith(".part.png")):
            capture["failed"] = True
            raise OSError("scanner held the part file")
        return real_stat(self, *args, **kwargs)

    original = (recorder.SHOT_DIR, recorder.subprocess.run, recorder._notify,
                recorder._log, Path.stat)
    recorder.SHOT_DIR = shots
    recorder.subprocess.run = fake_run
    recorder._notify = notices.append
    recorder._log = lambda text: None
    Path.stat = flaky_stat
    try:
        try:
            recorder._take_screenshot()
        except OSError as e:
            raise AssertionError(f"a screenshot stat race raised: {e!r}")
    finally:
        (recorder.SHOT_DIR, recorder.subprocess.run, recorder._notify,
         recorder._log, Path.stat) = original
    pngs = [p for p in shots.glob("*.png") if ".part." not in p.name]
    check(len(pngs) == 1,
          f"a stat race lost the screenshot: {list(shots.iterdir())!r}")
    check(pngs[0].read_bytes() == b"png",
          "the screenshot was not published intact")
    check(any(text.startswith("Screenshot saved") for text in notices),
          f"no saved notice after the stat race: {notices!r}")


def test_trim_error_is_reported(root):
    clip = root / "trim-error.mp4"
    clip.write_bytes(b"x")

    class Sink:
        def __init__(self):
            self.calls = []

        def emit(self, *args):
            self.calls.append(args)

    sink = Sink()
    row = studio.ClipRow(clip, lambda: None, trim_done=sink)
    original = studio.trim_clip_ranges
    studio.trim_clip_ranges = lambda path, ranges: (
        _ for _ in ()).throw(OSError("disk full"))
    try:
        try:
            row._run_trim([(0.0, 1.0)])
        except OSError as e:
            raise AssertionError(f"a trim failure escaped the worker: {e!r}")
    finally:
        studio.trim_clip_ranges = original
        row.close()
        row.deleteLater()
        app.processEvents()
    check(len(sink.calls) == 1,
          f"a failed trim emitted {len(sink.calls)} result(s)")
    source, saved, attempted = sink.calls[0]
    check(source == str(clip) and saved == [] and attempted == 1,
          f"a failed trim reported {sink.calls[0]!r}")


def test_failed_open_after_row_deleted_is_silent(root):
    shot = root / "deleted-open.png"
    make_png(shot)
    row = row_for(shot)
    row.deleteLater()
    app.sendPostedEvents(row, QEvent.DeferredDelete)
    app.processEvents()
    original = studio.os.startfile
    studio.os.startfile = lambda path: (_ for _ in ()).throw(
        OSError("no player"))
    try:
        try:
            row._launch()
        except RuntimeError as e:
            raise AssertionError(
                f"a deleted row crashed on open failure: {e!r}")
    finally:
        studio.os.startfile = original


def test_player_stop_reaps_process_and_closes_pipe(root):
    player = studio._Player(root / "preview-stop.mp4", (640, 360))
    events = []

    class FakePipe:
        def close(self):
            events.append("close")

    class FakeProc:
        def __init__(self):
            self.stdout = FakePipe()

        def kill(self):
            events.append("kill")

        def wait(self, timeout=None):
            events.append(("wait", timeout))
            return 0

    player._proc = FakeProc()
    player.stop()
    check(player._proc is None, "stopped player kept its process reference")
    check("kill" in events, f"stopped player did not kill ffmpeg: {events!r}")
    kill_at = events.index("kill")
    wait_at = next((i for i, event in enumerate(events)
                    if isinstance(event, tuple) and event[0] == "wait"), None)
    check(wait_at is not None and kill_at < wait_at,
          f"stopped player did not wait for the killed process: {events!r}")
    check("close" in events,
          f"stopped player left its stdout pipe open: {events!r}")


def test_corrupt_thumbnail_output_not_cached(root):
    media = root / "corrupt-thumb-out"
    thumbs = root / "corrupt-thumb-out-cache"
    media.mkdir()
    clip = media / "silent.mp4"
    clip.write_bytes(b"x")
    calls = []

    def corrupt_run(args):
        calls.append(args)
        Path(args[-1]).write_bytes(b"not an image")
        return SimpleNamespace(returncode=0)

    original = (studio.THUMB_DIR, studio.duration, studio._run)
    studio.THUMB_DIR = thumbs
    studio.duration = lambda path: 10.0
    studio._run = corrupt_run
    try:
        check(_real_thumbnail(clip) is None,
              "a corrupt frame output was reported as a thumbnail")
        check(_real_thumbnail(clip) is None,
              "a corrupt frame output was reused from the cache")
        ours = [a for a in calls if str(clip) in a]
        check(len(ours) == 2,
              f"a corrupt thumbnail was cached after {len(ours)} run(s)")
        check(not list(thumbs.glob("*.png")),
              "a corrupt frame left files in the thumbnail cache")
    finally:
        studio.THUMB_DIR, studio.duration, studio._run = original


def test_send_to_phone_menu_and_bulk_button(root):
    path = root / "2026-12-23_send.mp4"
    path.write_bytes(b"x")
    sent = []
    row = studio.ClipRow(path, lambda: None, on_send=sent.append)
    row.resize(700, studio.THUMB_H + 20)
    row.show()
    app.processEvents()
    actions = row.context_menu().actions()
    send = next((a for a in actions if a.text() == "Send to phone"), None)
    check(send is not None and send.isEnabled(), "Send to phone is missing")
    send.trigger()
    check(sent == [path], f"Send to phone handed over {sent!r}")

    listing = studio.QVBoxLayout()
    listing.addWidget(row)
    listing.addStretch(1)
    fake = SimpleNamespace(list=listing, _selected={str(path)},
                           bulk_delete=QPushButton(),
                           bulk_send=QPushButton(),
                           select_all=QPushButton())
    studio.Studio._update_selection_ui(fake)
    check(not fake.bulk_send.isHidden(), "Send to phone hidden with a selection")
    check(fake.bulk_send.text() == "Send to phone (1)",
          f"Send to phone label {fake.bulk_send.text()!r}")
    fake._selected = set()
    studio.Studio._update_selection_ui(fake)
    check(fake.bulk_send.isHidden(), "Send to phone shown with no selection")
    row.close()
    row.deleteLater()
    app.processEvents()


def test_send_worker_reports_results(root):
    paths = [root / "one.mp4", root / "two.mp4"]
    for path in paths:
        path.write_bytes(b"x")
    phone = {"id": "p1", "name": "Pixel 8", "host": "127.0.0.1", "port": 1,
             "token": "a" * 64}
    results = []
    progress = []
    fake = SimpleNamespace(mobile_done=SimpleNamespace(emit=results.append),
                           mobile_progress=SimpleNamespace(emit=progress.append))
    calls = []
    original = studio.mobile.send

    def ok(target, path, progress=None):
        calls.append(path)
        if progress:
            progress(0, 1)
            progress(1, 1)
        return target

    studio.mobile.send = ok
    try:
        studio.Studio._send_worker(fake, phone, paths)
        check(calls == paths, f"uploaded {calls!r}")
        check(results[-1]["sent"] == 2 and not results[-1]["errors"],
              f"success result {results[-1]!r}")
        check(results[-1]["name"] == "Pixel 8", results[-1])
        percents = [info["percent"] for info in progress]
        check(percents == [0, 50, 50, 100], f"progress percents {percents!r}")
        check(progress[1]["name"] == "one.mp4"
              and progress[1]["index"] == 1 and progress[1]["count"] == 2,
              progress[1])
        check(progress[-1]["name"] == "two.mp4"
              and progress[-1]["done"] == 2 and progress[-1]["total"] == 2,
              progress[-1])

        def fail(target, path, progress=None):
            raise studio.mobile.AuthError("Pair it again.")

        studio.mobile.send = fail
        studio.Studio._send_worker(fake, phone, paths)
        check(results[-1]["sent"] == 0 and results[-1]["auth"],
              f"auth failure result {results[-1]!r}")
        check(any("Pair it again." in line for line in results[-1]["errors"]),
              results[-1])
    finally:
        studio.mobile.send = original


def test_transfer_progress_dialog(root):
    host = QWidget()
    dialog = studio.TransferProgressDialog(host, "Pixel 8", 2)
    dialog.show()
    app.processEvents()
    check(dialog.isWindow() and dialog is not host,
          "progress must be its own window")
    check(dialog.isVisible(), "progress window did not show")
    check("Pixel 8" in dialog.windowTitle() or any(
        "Pixel 8" in label.text() for label in dialog.findChildren(QLabel)),
        "phone name missing")
    percent = dialog.findChild(QLabel, "transferPercent")
    name = dialog.findChild(QLabel, "transferFile")
    meta = dialog.findChild(QLabel, "transferMeta")
    bar = dialog.findChild(studio.QProgressBar, "transferBar")
    check(percent is not None and name is not None and meta is not None
          and bar is not None, "progress widgets missing")
    dialog.update_progress({"percent": 37, "done": 37 * 2**20,
                            "total": 100 * 2**20, "name": "clip.mp4",
                            "index": 1, "count": 2})
    check(percent.text() == "37%" and bar.value() == 37,
          f"percent {percent.text()!r} / bar {bar.value()}")
    check(name.text() == "clip.mp4", name.text())
    check("File 1 of 2" in meta.text() and "37 MB of 100 MB" in meta.text(),
          meta.text())
    dialog.update_progress({"percent": 150, "done": 100, "total": 100,
                            "name": "b.mp4", "index": 2, "count": 2})
    check(percent.text() == "100%" and bar.value() == 100,
          f"clamp high {percent.text()!r}")
    dialog.update_progress({"percent": -4, "done": 0, "total": 100,
                            "name": "b.mp4", "index": 2, "count": 2})
    check(percent.text() == "0%" and bar.value() == 0,
          f"clamp low {percent.text()!r}")

    # Studio forwards worker progress to the window and closes it when done.
    owner = SimpleNamespace(transfer_dialog=dialog)
    studio.Studio._mobile_progress(owner, {"percent": 100, "done": 1,
                                           "total": 1, "name": "clip.mp4",
                                           "index": 2, "count": 2})
    check(percent.text() == "100%" and bar.value() == 100,
          f"studio forward {percent.text()!r}")
    studio.Studio._close_transfer_progress(owner)
    check(owner.transfer_dialog is None, "dialog not cleared")
    app.processEvents()
    host.deleteLater()
    app.processEvents()


def test_preferences_mobile_page(root):
    class MemorySettings:
        def __init__(self):
            self.data = {}

        def value(self, key, default=None, type=None):
            value = self.data.get(key, default)
            if type is bool and isinstance(value, str):
                return value.lower() in ("1", "true", "yes")
            return value

        def setValue(self, key, value):
            self.data[key] = value

        def sync(self):
            pass

    class FakeStudio(QWidget):
        def __init__(self):
            super().__init__()
            self.settings = MemorySettings()
            self.replay_seconds = 300
            self.root = SimpleNamespace(set_grain=lambda on: None)

        def set_replay_seconds(self, value):
            self.replay_seconds = value

        def set_always_on_top(self, on):
            pass

        def refresh(self):
            pass

        def pair_phone(self):
            pass

        def forget_phone(self):
            pass

    original = studio.mic_devices
    studio.mic_devices = lambda: []
    try:
        dialog = studio.Settings(FakeStudio())
        dialog.show()
        app.processEvents()
        names = [dialog.nav.item(i).text() for i in range(dialog.nav.count())]
        check("Mobile" in names, f"preferences sections {names!r}")
        check("No phone paired yet." in dialog.mobile_status.text(),
              dialog.mobile_status.text())
        check(dialog.mobile_forget.isHidden(), "Forget shown with no phone")
        import json
        saved = {"id": "p1", "name": "Pixel 8", "host": "192.168.1.9",
                 "port": 47826, "token": "b" * 64}
        dialog.studio.settings.data["mobile_phone"] = json.dumps(saved)
        dialog.update_mobile()
        check("Pixel 8" in dialog.mobile_status.text(),
              dialog.mobile_status.text())
        check(not dialog.mobile_forget.isHidden(),
              "Forget hidden with a paired phone")
        dialog.close()
        dialog.deleteLater()
        app.processEvents()
    finally:
        studio.mic_devices = original


def test_footer_phone_status_follows_pairing(root):
    with sandboxed_studio(root, "phone-status") as win:
        check(win.phone_status.text() == "Phone not paired",
              f"initial status {win.phone_status.text()!r}")
        saved = {"id": "p1", "name": "Pixel 8", "host": "192.168.1.9",
                 "port": 47826, "token": "b" * 64}
        win.set_mobile_phone(saved)
        check(win.phone_status.text() == "Phone paired",
              f"status after pairing {win.phone_status.text()!r}")
        win.set_mobile_phone(None)
        check(win.phone_status.text() == "Phone not paired",
              f"status after forgetting {win.phone_status.text()!r}")
        win.settings.setValue("mobile_phone", "{not json")
        win.refresh()
        check(win.phone_status.text() == "Phone not paired",
              f"corrupt phone setting shown as paired: "
              f"{win.phone_status.text()!r}")


def test_auto_send_hands_clip_to_mobile(root):
    import recorder
    calls = []
    original = recorder.mobile.auto_export
    recorder.mobile.auto_export = (lambda path, log=None:
                                   calls.append((path, log)))
    try:
        clip = root / "saved.mp4"
        recorder._auto_send(clip)
    finally:
        recorder.mobile.auto_export = original
    check(calls == [(clip, recorder._log)], f"auto-send calls {calls!r}")


class _FakeResponse:
    def __init__(self, data, url="https://github.com/fragloop", headers=None):
        self._stream = io.BytesIO(data)
        self._url = url
        self.headers = headers or {}

    def read(self, size=-1):
        return self._stream.read(size)

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_updater_release_parsing(root):
    import json

    digest = "sha256:" + "a" * 64
    payload = [
        {"tag_name": "mobile-9.0.0", "draft": False, "prerelease": False,
         "assets": [{"name": "Fragloop-Mobile-9.0.0.apk",
                     "browser_download_url": "https://github.com/x/a.apk",
                     "size": 10, "digest": digest}]},
        {"tag_name": "v9.9.9", "draft": True, "prerelease": False,
         "assets": [{"name": "Fragloop-9.9.9-win64-setup.exe",
                     "browser_download_url": "https://github.com/x/9.9.9.exe",
                     "size": 10, "digest": digest}]},
        {"tag_name": "v9.8.8", "draft": False, "prerelease": True,
         "assets": [{"name": "Fragloop-9.8.8-win64-setup.exe",
                     "browser_download_url": "https://github.com/x/9.8.8.exe",
                     "size": 10, "digest": digest}]},
        {"tag_name": "v9.7.7", "draft": False, "prerelease": False,
         "assets": [{"name": "Fragloop-9.7.7-win64-setup.exe",
                     "browser_download_url": "http://github.com/x/9.7.7.exe",
                     "size": 10, "digest": digest}]},
        {"tag_name": "v1.1.0", "draft": False, "prerelease": False,
         "assets": [{"name": "Fragloop-1.1.0-win64-setup.exe",
                     "browser_download_url":
                         "https://github.com/x/Fragloop-1.1.0-win64-setup.exe",
                     "size": 100, "digest": digest}]},
        {"tag_name": "v1.2.0", "draft": False, "prerelease": False,
         "assets": [
             {"name": "Fragloop-1.2.0-win64-portable.zip",
              "browser_download_url": "https://github.com/x/p.zip",
              "size": 200, "digest": digest},
             {"name": "Fragloop-1.2.0-win64-setup.exe",
              "browser_download_url":
                  "https://github.com/x/Fragloop-1.2.0-win64-setup.exe",
              "size": 1234, "digest": digest},
             {"name": "SHA256SUMS.txt",
              "browser_download_url":
                  "https://github.com/x/SHA256SUMS.txt",
              "size": 90, "digest": digest}]},
    ]
    best = updater.parse_releases(payload)
    check(best is not None, "release not found")
    check(best["version"] == "1.2.0" and best["size"] == 1234
          and best["digest"] == digest and best["filename"]
          == "Fragloop-1.2.0-win64-setup.exe", f"best {best!r}")
    check(best["sums_url"] == "https://github.com/x/SHA256SUMS.txt",
          f"sums url {best['sums_url']!r}")
    check(updater.latest(payload, "1.1.0")["version"] == "1.2.0",
          "newer release not selected for 1.1.0")
    check(updater.latest(payload, "1.2.0") is None, "same release offered")
    check(updater.latest(payload, "1.3.0") is None, "older release offered")
    check(updater.is_newer("1.10.0", "1.9.9"), "1.10.0 not newer than 1.9.9")
    check(not updater.is_newer("1.0", "1.0.0"), "1.0 != 1.0.0")
    check(not updater.is_newer("nightly", "1.0.0"), "bad version accepted")
    higher = [{"name": "Fragloop-1.9.0-win64-setup.exe",
               "browser_download_url": "https://github.com/x/1.9.exe",
               "size": 1},
              {"name": "Fragloop-1.10.0-win64-setup.exe",
               "browser_download_url": "https://github.com/x/1.10.exe",
               "size": 1}]
    check(updater.parse_releases([{"assets": higher}])["version"] == "1.10.0",
          "numeric release sort failed")
    try:
        updater.parse_releases({"not": "a list"})
    except updater.UpdateError:
        pass
    else:
        check(False, "bad release list accepted")

    requested = []

    def open_api(request, timeout=None):
        requested.append((request.full_url, request.get_header("User-agent"),
                          request.get_header("Accept")))
        return _FakeResponse(json.dumps(payload).encode())

    found = updater.check("1.1.0", open_url=open_api)
    check(found and found["version"] == "1.2.0", f"check returned {found!r}")
    check(requested and "releases" in requested[0][0]
          and "Fragloop-Desktop/1.1.0" == requested[0][1]
          and requested[0][2] == "application/vnd.github+json",
          f"API request {requested!r}")
    check(updater.check("1.2.0", open_url=open_api) is None,
          "check offered same version")

    def failing(request, timeout=None):
        raise OSError("offline")

    try:
        updater.check("1.1.0", open_url=failing)
    except updater.UpdateError as exc:
        check("GitHub" in str(exc), f"network error text {exc}")
    else:
        check(False, "network failure not reported")


def test_updater_download(root):
    data = bytes(range(256)) * 800
    digest = hashlib.sha256(data).hexdigest()
    release = {
        "version": "1.2.0",
        "filename": "Fragloop-1.2.0-win64-setup.exe",
        "url": "https://github.com/dl/setup.exe",
        "size": len(data),
        "digest": "sha256:" + digest,
        "sums_url": "",
    }
    folder = root / "updates"
    folder.mkdir()
    stale = folder / "Fragloop-1.1.0-win64-setup.exe"
    stale.write_bytes(b"old")
    stale_part = folder / "Fragloop-1.0.0-win64-setup.exe.part"
    stale_part.write_bytes(b"part")
    progress = []
    requested = []

    def open_ok(request, timeout=None):
        requested.append(request.full_url)
        return _FakeResponse(data, headers={"Content-Length": str(len(data))})

    result = updater.download(
        release, folder, progress=lambda d, t: progress.append((d, t)),
        open_url=open_ok)
    check(result == folder / "Fragloop-1.2.0-win64-setup.exe"
          and result.read_bytes() == data, f"download result {result}")
    check(not stale.exists() and not stale_part.exists(),
          "previous update downloads were kept")
    check(progress and progress[-1] == (len(data), len(data))
          and all(0 <= done <= total == len(data)
                  for done, total in progress)
          and [d for d, _ in progress] == sorted(d for d, _ in progress),
          f"progress {progress!r}")
    check(requested == ["https://github.com/dl/setup.exe"],
          f"download URL {requested!r}")

    # A bad checksum fails and removes the .part file, leaving the old file.
    bad = dict(release, digest="sha256:" + "0" * 64)
    try:
        updater.download(bad, folder, open_url=open_ok)
    except updater.UpdateError as exc:
        check("checksum" in str(exc).lower(), f"checkup error {exc}")
    else:
        check(False, "bad checksum accepted")
    part = folder / "Fragloop-1.2.0-win64-setup.exe.part"
    check(not part.exists(), "bad checksum left a .part file")
    check(result.exists(), "failed download removed the valid file")

    # Wrong size is rejected too.
    try:
        updater.download(dict(release, size=len(data) + 1), folder,
                         open_url=open_ok)
    except updater.UpdateError as exc:
        check("incomplete" in str(exc).lower(), f"size error {exc}")
    else:
        check(False, "incomplete download accepted")
    check(not part.exists(), "short download left a .part file")

    # Cancel stops the transfer and cleans the partial file.
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        return calls["n"] > 1

    try:
        updater.download(release, folder, cancel=cancel, open_url=open_ok)
    except updater.UpdateCancelled:
        pass
    else:
        check(False, "cancelled download completed")
    check(not part.exists(), "cancelled download left a .part file")

    # Fallback to SHA256SUMS.txt when the API asset digest is missing.
    sums_calls = []

    def open_sums(request, timeout=None):
        sums_calls.append(request.full_url)
        if request.full_url.endswith("SHA256SUMS.txt"):
            return _FakeResponse(
                (digest + "  Fragloop-1.2.0-win64-setup.exe\n").encode(),
                url=request.full_url)
        return open_ok(request, timeout)

    fallback = dict(release, digest="",
                    sums_url="https://github.com/x/SHA256SUMS.txt")
    result2 = updater.download(fallback, root / "updates2", open_url=open_sums)
    check(result2.read_bytes() == data and len(sums_calls) == 2,
          f"checksum fallback calls {sums_calls!r}")

    # Plain HTTP and missing checksums are refused before any download.
    before = len(sums_calls)
    for broken in (dict(release, url="http://github.com/x.exe"),
                   dict(release, digest="", sums_url="")):
        try:
            updater.download(broken, root / "updates3", open_url=open_sums)
        except updater.UpdateError:
            pass
        else:
            check(False, f"unsafe release accepted: {broken!r}")
    check(len(sums_calls) == before, "unsafe release touched the network")


def test_updater_helper_and_cleanup(root):
    app_dir = root / "Fragloop"
    app_dir.mkdir()
    exe = app_dir / "Fragloop.exe"
    exe.write_bytes(b"new")
    old = app_dir / "Fragloop.exe.old"
    old.write_bytes(b"old")
    prev = app_dir / "Fragloop.exe.prev"
    prev.write_bytes(b"prev")
    keep = app_dir / "readme.txt"
    keep.write_text("keep")
    removed = updater.cleanup_legacy(app_dir)
    check(set(removed) == {old, prev}, f"legacy cleanup {removed!r}")
    check(not old.exists() and not prev.exists(), "old app binaries kept")
    check(exe.exists() and keep.exists(), "legacy cleanup removed wrong files")

    installer = root / "Fragloop-1.2.0-win64-setup.exe"
    installer.write_bytes(b"setup")
    script = updater.write_helper(
        installer, app_dir, update_dir=root / "updates",
        log_file=root / "update.log", wait_pid=1234)
    check(script.exists() and script.name == "apply-update.ps1",
          "helper script missing")
    check(script.read_bytes().startswith(b"\xef\xbb\xbf"),
          "helper script has no UTF-8 BOM for PowerShell 5")
    text = script.read_text(encoding="utf-8-sig")
    check("'/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART'" in text,
          "silent installer flags missing")
    check(str(installer.resolve()) in text and str(app_dir.resolve()) in text
          and "$WaitPid = 1234" in text, "helper paths/pid missing")
    check("'Fragloop.exe.old', 'Fragloop.exe.prev'" in text,
          "helper cleanup list missing")
    check("Stop-App" in text and "Start-Process" in text
          and "Get-InstallDir" in text, "helper actions missing")
    check(updater.UNINSTALL_KEY.split("\\")[-1] in text,
          "helper uninstall key missing")
    check("$PSCommandPath" in text, "helper does not remove itself")

    quoted = root / "O'Brien"
    quoted.mkdir()
    script2 = updater.write_helper(
        installer, quoted, update_dir=root / "updates2",
        log_file=root / "update2.log")
    check("O''Brien" in script2.read_text(encoding="utf-8-sig"),
          "PowerShell single quote not escaped")

    try:
        updater.apply_update(root / "missing.exe", app_dir=app_dir)
    except updater.UpdateError as exc:
        check("missing" in str(exc).lower(), f"missing installer error {exc}")
    else:
        check(False, "missing installer started the helper")


def test_update_dialog(root):
    host = QWidget()
    dialog = studio.UpdateDialog(host, "1.2.0")
    dialog.show()
    app.processEvents()
    check(dialog.isWindow() and dialog is not host,
          "update progress must be its own window")
    check(dialog.isVisible(), "update window did not show")
    bar = dialog.findChild(studio.QProgressBar, "updateBar")
    percent = dialog.findChild(QLabel, "updatePercent")
    status = dialog.findChild(QLabel, "updateStatus")
    check(bar is not None and percent is not None and status is not None,
          "update progress widgets missing")
    check("1.2.0" in dialog.heading.text(), dialog.heading.text())
    dialog.update_progress(50, 100)
    check(percent.text() == "50%" and bar.value() == 50
          and "of" in status.text(), f"{percent.text()} {status.text()}")
    dialog.update_progress(200, 100)
    check(percent.text() == "100%" and bar.value() == 100,
          f"clamp high {percent.text()}")
    dialog.update_progress(2048, 0)
    check(percent.text() == "0%" and "downloaded" in status.text(),
          f"unknown total {percent.text()} {status.text()}")

    cancelled = []
    dialog.cancel_requested.connect(lambda: cancelled.append(True))
    dialog.cancel_btn.click()
    app.processEvents()
    check(cancelled == [True] and not dialog.cancel_btn.isEnabled()
          and "Cancelling" in dialog.cancel_btn.text(),
          f"cancel click {cancelled!r} {dialog.cancel_btn.text()!r}")
    dialog.set_installing()
    check("Installing" in dialog.heading.text() and dialog.cancel_btn.isHidden()
          and bar.value() == 100, "installing state wrong")
    dialog.close()
    app.processEvents()
    check(dialog.isVisible(), "installing dialog closed on X")
    dialog.set_error("Download failed")
    check(dialog.heading.text() == "Update failed"
          and dialog.error.text() == "Download failed"
          and dialog.cancel_btn.text() == "Close",
          f"error state {dialog.heading.text()} {dialog.error.text()}")
    dialog.close()
    app.processEvents()
    check(not dialog.isVisible(), "error dialog did not close")
    dialog.show()
    dialog.set_up_to_date("1.2.0")
    check(dialog.heading.text() == "You're up to date"
          and "No updates for now" in dialog.status.text()
          and dialog.cancel_btn.text() == "Close"
          and dialog.bar.isHidden() and dialog.percent.isHidden(),
          f"up-to-date state {dialog.heading.text()} {dialog.status.text()}")
    dialog.close()
    app.processEvents()
    check(not dialog.isVisible(), "up-to-date dialog did not close on X")
    dialog.show()
    dialog.set_check_error("offline")
    check(dialog.heading.text() == "Couldn't check for updates"
          and dialog.error.text() == "offline"
          and dialog.cancel_btn.text() == "Close",
          f"check error state {dialog.heading.text()} {dialog.error.text()}")
    dialog.cancel_btn.click()
    app.processEvents()
    check(not dialog.isVisible(), "check error dialog did not close")
    dialog.deleteLater()
    host.deleteLater()
    app.processEvents()


def test_update_ui_state(root):
    class FakeButton:
        def __init__(self):
            self.visible = False
            self.label = ""
            self.enabled = True
            self.tooltip = ""
            self.name = ""

        def setText(self, text):
            self.label = text

        def setToolTip(self, text):
            self.tooltip = text

        def setAccessibleName(self, text):
            self.name = text

        def setEnabled(self, on):
            self.enabled = on

        def show(self):
            self.visible = True

        def hide(self):
            self.visible = False

    messages = []
    fake = SimpleNamespace(_update_checking=True, _update_manual=False,
                           _update_busy=False, _update_release=None,
                           update_btn=FakeButton())
    fake.update_btn.visible = True
    release = {"version": "1.3.0",
               "filename": "Fragloop-1.3.0-win64-setup.exe"}
    studio.Studio._on_update_checked(fake, {"release": release})
    check(fake.update_btn.visible and fake.update_btn.label == "Update now",
          f"available button {fake.update_btn.label!r}")
    check("1.3.0" in fake.update_btn.tooltip
          and "1.3.0" in fake.update_btn.name
          and fake._update_release == release
          and not fake._update_checking,
          f"available state {fake.update_btn.tooltip!r} "
          f"{fake.update_btn.name!r}")
    fake._update_checking = True
    studio.Studio._on_update_checked(fake, {"release": None, "error": ""})
    check(fake.update_btn.visible and fake.update_btn.label == "Update now"
          and fake.update_btn.tooltip == "Check for updates"
          and fake.update_btn.name == "Check for updates"
          and fake._update_release is None,
          f"up-to-date button {fake.update_btn.visible} "
          f"{fake.update_btn.tooltip!r} {fake.update_btn.name!r}")

    # Clicking Update now when current checks and reports the result.
    fake._show_update_message = lambda error="": messages.append(error)
    fake._update_checking = True
    fake._update_manual = True
    fake.update_btn.setEnabled(False)
    fake.update_btn.setText("Checking…")
    studio.Studio._on_update_checked(fake, {"release": None, "error": ""})
    check(messages == [""] and fake.update_btn.enabled
          and fake.update_btn.label == "Update now"
          and not fake._update_manual,
          f"manual up-to-date {messages!r} {fake.update_btn.label!r}")
    fake._update_checking = True
    fake._update_manual = True
    studio.Studio._on_update_checked(fake, {"release": None,
                                            "error": "GitHub returned HTTP 403."})
    check(messages[-1] == "GitHub returned HTTP 403."
          and fake.update_btn.enabled,
          f"manual check error {messages!r}")

    began = []
    fake._begin_update = lambda found: began.append(found)
    fake._update_checking = True
    fake._update_manual = True
    studio.Studio._on_update_checked(fake, {"release": release})
    check(began == [release] and fake._update_release == release
          and fake.update_btn.enabled,
          f"manual found release {began!r}")

    clicks = []
    idle = SimpleNamespace(_update_busy=False, _update_manual=False,
                           _update_release=None, _update_checking=False,
                           update_btn=FakeButton(),
                           check_updates=lambda: clicks.append("check"))
    studio.Studio.start_update(idle)
    check(clicks == ["check"] and idle._update_manual
          and not idle.update_btn.enabled
          and idle.update_btn.label == "Checking…",
          f"start update check {clicks!r} {idle.update_btn.label!r}")
    studio.Studio.start_update(idle)
    check(clicks == ["check"], "duplicate update click started another check")

    class DummyDialog:
        def __init__(self):
            self.calls = []
            self.error = ""

        def set_installing(self):
            self.calls.append("installing")

        def update_progress(self, done, total):
            self.calls.append((done, total))

        def set_error(self, message):
            self.error = message

        def hide(self):
            self.calls.append("hide")

        def deleteLater(self):
            self.calls.append("delete")

    dialog = DummyDialog()
    owner = SimpleNamespace(_update_dialog=dialog)
    studio.Studio._on_update_progress(owner, {"done": 10, "total": 50})
    studio.Studio._on_update_progress(owner, {"stage": "installing"})
    check(dialog.calls == [(10, 50), "installing"],
          f"progress forward {dialog.calls!r}")

    owner._update_busy = True
    owner._update_release = release
    owner._update_checking = True
    owner.update_btn = FakeButton()
    owner.update_btn.setEnabled(False)
    owner.update_btn.setText("Updating...")
    studio.Studio._on_update_finished(
        owner, {"ok": False, "error": "Download failed"})
    check(not owner._update_busy and owner.update_btn.enabled
          and owner.update_btn.label == "Update now"
          and dialog.error == "Download failed",
          f"error state {owner._update_busy} {owner.update_btn.label!r} "
          f"{dialog.error!r}")

    owner._update_busy = True
    owner.update_btn.setEnabled(False)
    studio.Studio._on_update_finished(owner, {"ok": False, "cancelled": True})
    check(not owner._update_busy and owner.update_btn.enabled
          and owner._update_dialog is None and "hide" in dialog.calls,
          "cancel state did not restore the button/dialog")

    events = []
    original_download = studio.updater.download
    original_apply = studio.updater.apply_update
    try:
        def fake_download(target_release, target, progress=None, cancel=None):
            progress(50, 100)
            return Path("setup.exe")

        applied = []
        studio.updater.download = fake_download
        studio.updater.apply_update = lambda path: applied.append(path)
        worker = SimpleNamespace(
            _update_cancelled=False,
            update_progress=SimpleNamespace(
                emit=lambda info: events.append(("progress", info))),
            update_finished=SimpleNamespace(
                emit=lambda info: events.append(("finished", info))))
        studio.Studio._update_worker(worker, release)
        check(applied == [Path("setup.exe")],
              f"installer not applied {applied!r}")
        check(("progress", {"done": 50, "total": 100}) in events
              and ("progress", {"stage": "installing"}) in events
              and events[-1] == ("finished", {"ok": True, "release": release}),
              f"worker events {events!r}")

        events.clear()
        worker._update_cancelled = True
        studio.Studio._update_worker(worker, release)
        check(applied == [Path("setup.exe")]
              and events[-1][1].get("cancelled") is True,
              f"cancelled worker {events!r}")

        def failing_download(*args, **kwargs):
            raise studio.updater.UpdateError("checksum mismatch")

        studio.updater.download = failing_download
        events.clear()
        worker._update_cancelled = False
        studio.Studio._update_worker(worker, release)
        check(events[-1] == ("finished", {"ok": False,
                                          "error": "checksum mismatch"}),
              f"failed worker {events!r}")
    finally:
        studio.updater.download = original_download
        studio.updater.apply_update = original_apply


def test_screenshot_uses_gdi_while_fragloop_is_capturing(root):
    import recorder
    shots = root / "shot-gdi-active"
    notices, calls = [], []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        Path(cmd[-1]).write_bytes(b"png")
        return SimpleNamespace(returncode=0)

    original = (recorder.SHOT_DIR, recorder.subprocess.run, recorder._notify,
                recorder._log, recorder._buffer_on, recorder._recording)
    recorder.SHOT_DIR = shots
    recorder.subprocess.run = fake_run
    recorder._notify = notices.append
    recorder._log = lambda text: None
    recorder._buffer_on = False
    recorder._recording = True
    try:
        recorder._take_screenshot()
    finally:
        (recorder.SHOT_DIR, recorder.subprocess.run, recorder._notify,
         recorder._log, recorder._buffer_on, recorder._recording) = original
    check(len(calls) == 1, f"screenshot ran {len(calls)} captures")
    check(any("gdigrab" in part for part in calls[0])
          and not any("ddagrab" in part for part in calls[0]),
          "an active capture did not switch the screenshot to GDI")
    pngs = [p for p in shots.glob("*.png") if ".part." not in p.name]
    check(len(pngs) == 1
          and any(text.startswith("Screenshot saved") for text in notices),
          f"screenshot with active capture was not saved: {notices!r}")


def test_screenshot_falls_back_to_gdi_when_duplication_busy(root):
    import recorder
    shots = root / "shot-gdi-fallback"
    notices, calls = [], []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if any("ddagrab" in part for part in cmd):
            return SimpleNamespace(returncode=1)
        Path(cmd[-1]).write_bytes(b"png")
        return SimpleNamespace(returncode=0)

    original = (recorder.SHOT_DIR, recorder.subprocess.run, recorder._notify,
                recorder._log, recorder._buffer_on, recorder._recording)
    recorder.SHOT_DIR = shots
    recorder.subprocess.run = fake_run
    recorder._notify = notices.append
    recorder._log = lambda text: None
    recorder._buffer_on = False
    recorder._recording = False
    try:
        recorder._take_screenshot()
    finally:
        (recorder.SHOT_DIR, recorder.subprocess.run, recorder._notify,
         recorder._log, recorder._buffer_on, recorder._recording) = original
    check(len(calls) == 2,
          f"screenshot did not fall back after a duplication error: {calls!r}")
    check(any("ddagrab" in part for cmd in calls for part in cmd)
          and any("gdigrab" in part for cmd in calls for part in cmd),
          f"screenshot attempts were wrong: {calls!r}")
    pngs = [p for p in shots.glob("*.png") if ".part." not in p.name]
    check(len(pngs) == 1
          and any(text.startswith("Screenshot saved") for text in notices),
          f"GDI fallback screenshot was not saved: {notices!r}")


def test_manual_start_waits_for_first_buffer_segment(root):
    import recorder
    folder = root / "wait-first-buffer"
    folder.mkdir()
    records = root / "wait-first-records"
    seg = folder / "buf_1.mkv"
    seg.write_bytes(b"x")

    class Alive:
        def is_alive(self):
            return True

    alive = Alive()
    calls = []

    def segments():
        calls.append(1)
        return [] if len(calls) == 1 else [seg]

    notices = []
    original = (recorder.BUFFER_DIR, recorder.RECORD_DIR, recorder._buffer_on,
                recorder._buffer_thread, recorder._buf_audio_thread,
                recorder._mic_thread, recorder._mic_setting, recorder._icon,
                recorder._notify, recorder._log, recorder._recording,
                recorder._proc, recorder._video, recorder._final,
                recorder._manual_segments, recorder._manual_first,
                recorder._manual_video_keep, recorder._manual_audio_keep,
                recorder._audio_from_buffer, recorder._mic_from_buffer,
                recorder._mic_manual, recorder._audio_ok,
                recorder._closed_segments, recorder.BUFFER_START_WAIT,
                recorder.subprocess.Popen, recorder._quitting,
                recorder._buffer_stop.is_set())
    recorder.BUFFER_DIR = folder
    recorder.RECORD_DIR = records
    recorder._buffer_on = True
    recorder._buffer_thread = alive
    recorder._buf_audio_thread = alive
    recorder._mic_thread = None
    recorder._mic_setting = lambda: None
    recorder._icon = None
    recorder._notify = notices.append
    recorder._log = lambda text: None
    recorder._recording = False
    recorder._proc = None
    recorder._video = None
    recorder._manual_segments = None
    recorder._manual_first = None
    recorder._manual_video_keep = False
    recorder._manual_audio_keep = False
    recorder._audio_from_buffer = False
    recorder._mic_from_buffer = False
    recorder._mic_manual = False
    recorder._closed_segments = segments
    recorder.BUFFER_START_WAIT = 2
    recorder.subprocess.Popen = lambda *a, **k: (
        _ for _ in ()).throw(AssertionError("second capture started"))
    recorder._quitting = False
    recorder._buffer_stop.clear()
    try:
        recorder._start()
        check(recorder._recording, "buffer-backed recording did not start")
        check(recorder._proc is None,
              "a second encoder started while the buffer was starting")
        check(recorder._manual_segments == {seg}
              and recorder._manual_first == seg,
              "the first buffer segment was not picked up")
        check(recorder._audio_from_buffer,
              "buffer audio was not reused once the segment appeared")
        check(any(text.startswith("Recording ->") for text in notices),
              f"recording from buffer was not reported: {notices!r}")
    finally:
        (recorder.BUFFER_DIR, recorder.RECORD_DIR, recorder._buffer_on,
         recorder._buffer_thread, recorder._buf_audio_thread,
         recorder._mic_thread, recorder._mic_setting, recorder._icon,
         recorder._notify, recorder._log, recorder._recording,
         recorder._proc, recorder._video, recorder._final,
         recorder._manual_segments, recorder._manual_first,
         recorder._manual_video_keep, recorder._manual_audio_keep,
         recorder._audio_from_buffer, recorder._mic_from_buffer,
         recorder._mic_manual, recorder._audio_ok,
         recorder._closed_segments, recorder.BUFFER_START_WAIT,
         recorder.subprocess.Popen, recorder._quitting) = original[:26]
        recorder._buffer_stop.set() if original[26] else recorder._buffer_stop.clear()


def test_manual_start_refuses_conflict_with_starting_buffer(root):
    import recorder
    folder = root / "starting-buffer"
    folder.mkdir()
    records = root / "starting-buffer-records"

    class Alive:
        def is_alive(self):
            return True

    alive = Alive()
    notices, logs = [], []
    original = (recorder.BUFFER_DIR, recorder.RECORD_DIR, recorder._buffer_on,
                recorder._buffer_thread, recorder._buf_audio_thread,
                recorder._mic_thread, recorder._mic_setting, recorder._icon,
                recorder._notify, recorder._log, recorder._recording,
                recorder._proc, recorder._video, recorder._final,
                recorder._manual_segments, recorder._manual_first,
                recorder._manual_video_keep, recorder._manual_audio_keep,
                recorder._audio_from_buffer, recorder._mic_from_buffer,
                recorder._mic_manual, recorder._audio_ok,
                recorder._closed_segments, recorder.BUFFER_START_WAIT,
                recorder.subprocess.Popen, recorder._quitting,
                recorder._buffer_stop.is_set())
    recorder.BUFFER_DIR = folder
    recorder.RECORD_DIR = records
    recorder._buffer_on = True
    recorder._buffer_thread = alive
    recorder._buf_audio_thread = alive
    recorder._mic_thread = None
    recorder._mic_setting = lambda: None
    recorder._icon = None
    recorder._notify = notices.append
    recorder._log = logs.append
    recorder._recording = False
    recorder._proc = None
    recorder._video = None
    recorder._manual_segments = None
    recorder._manual_first = None
    recorder._manual_video_keep = False
    recorder._manual_audio_keep = False
    recorder._audio_from_buffer = False
    recorder._mic_from_buffer = False
    recorder._mic_manual = False
    recorder._closed_segments = lambda: []
    recorder.BUFFER_START_WAIT = 0.3
    recorder.subprocess.Popen = lambda *a, **k: (
        _ for _ in ()).throw(AssertionError("second capture started"))
    recorder._quitting = False
    recorder._buffer_stop.clear()
    try:
        recorder._start()
        check(not recorder._recording,
              "a recording started beside a still-starting buffer")
        check(recorder._proc is None and recorder._manual_segments is None,
              "a conflicting direct capture was launched")
        check(recorder._manual_audio_keep is False,
              "an aborted start kept buffer audio chunks")
        check(any("could not start" in text for text in notices),
              f"the aborted start was not reported: {notices!r}")
        check(any("no segments yet" in text for text in logs),
              f"the aborted start was not logged: {logs!r}")
    finally:
        (recorder.BUFFER_DIR, recorder.RECORD_DIR, recorder._buffer_on,
         recorder._buffer_thread, recorder._buf_audio_thread,
         recorder._mic_thread, recorder._mic_setting, recorder._icon,
         recorder._notify, recorder._log, recorder._recording,
         recorder._proc, recorder._video, recorder._final,
         recorder._manual_segments, recorder._manual_first,
         recorder._manual_video_keep, recorder._manual_audio_keep,
         recorder._audio_from_buffer, recorder._mic_from_buffer,
         recorder._mic_manual, recorder._audio_ok,
         recorder._closed_segments, recorder.BUFFER_START_WAIT,
         recorder.subprocess.Popen, recorder._quitting) = original[:26]
        recorder._buffer_stop.set() if original[26] else recorder._buffer_stop.clear()


def test_buffer_supervisor_reports_unexpected_error(root):
    import recorder
    folder = root / "supervisor-error"
    folder.mkdir(exist_ok=True)
    events = []

    class FakeProc:
        returncode = None

        def poll(self):
            return None

        def terminate(self):
            events.append("terminate")

        def kill(self):
            events.append("kill")

        def wait(self, timeout=None):
            events.append(("wait", timeout))
            return 0

    fake = FakeProc()
    logs, failures = [], []
    original = (recorder.BUFFER_DIR, recorder._buffer_proc,
                recorder._buffer_stop.is_set(), recorder._encoder,
                recorder._capture_fps, recorder._video_bitrate,
                recorder._capture_filter, recorder._video_args,
                recorder._keyframe_args, recorder._prune_buffer,
                recorder.subprocess.Popen, recorder._log, recorder._notify,
                recorder._buffer_fail, recorder.time)
    recorder.BUFFER_DIR = folder
    recorder._buffer_proc = None
    recorder._buffer_stop.clear()
    recorder._encoder = lambda: "libx265"
    recorder._capture_fps = lambda encoder: 60
    recorder._video_bitrate = lambda: 80
    recorder._capture_filter = lambda encoder: []
    recorder._video_args = lambda mbps, encoder: []
    recorder._keyframe_args = lambda fps, seg, encoder: []
    recorder._prune_buffer = lambda: (_ for _ in ()).throw(
        RuntimeError("prune boom"))
    recorder.subprocess.Popen = lambda *args, **kwargs: fake
    recorder._log = logs.append
    recorder._notify = lambda text: None
    recorder._buffer_fail = lambda log_message, user_message: failures.append(
        (log_message, user_message))
    recorder.time = SimpleNamespace(
        time=time.time, monotonic=time.monotonic, sleep=lambda seconds: None)
    try:
        try:
            recorder._buffer_supervisor()
        except Exception as e:
            raise AssertionError(f"supervisor error escaped: {e!r}")
    finally:
        (recorder.BUFFER_DIR, recorder._buffer_proc, recorder._encoder,
         recorder._capture_fps, recorder._video_bitrate,
         recorder._capture_filter, recorder._video_args,
         recorder._keyframe_args, recorder._prune_buffer,
         recorder.subprocess.Popen, recorder._log, recorder._notify,
         recorder._buffer_fail, recorder.time) = (
            original[0], original[1], original[3], original[4], original[5],
            original[6], original[7], original[8], original[9], original[10],
            original[11], original[12], original[13], original[14])
        recorder._buffer_stop.set() if original[2] else recorder._buffer_stop.clear()
    check(len(failures) == 1
          and "unexpected" in failures[0][0].lower(),
          f"supervisor error did not stop the buffer cleanly: {failures!r}")
    check("terminate" in events,
          f"a spawned buffer ffmpeg outlived the supervisor: {events!r}")
    check(any("buffer supervisor failed" in text and "prune boom" in text
              for text in logs),
          f"the supervisor error was not logged: {logs!r}")


def main():
    tests = [test_types_and_labels, test_drag_shares_file_url,
             test_drag_starts_after_threshold,
             test_thumbnail_loading_is_async,
             test_animations,
             test_open_does_not_block, test_failed_open_reports_on_ui_thread,
             test_delete_failure_is_reported,
             test_library_filter, test_library_scans_capture_folders,
             test_library_folder_vanishes, test_filename_is_plain_text,
             test_pending_rows, test_pending_finishes, test_library_sort,
             test_screenshot_parts_stay_hidden,
             test_stale_thumbnail_cache_is_pruned, test_image_caps,
             test_thumbnail_failure_not_cached,
             test_thumbnail_png_failure_not_cached,
             test_corrupt_thumbnail_cache_is_rebuilt,
             test_stale_thumbnail_parts_are_pruned,
             test_same_stem_clips_keep_separate_cache,
             test_select_all_hidden_for_pending_rows,
             test_trim_marks_reject_collapse,
             test_clock_text,
             test_size_text_boundaries,
             test_thumbnail_missing_source,
             test_short_clip_thumbnail_seek,
             test_missing_strip_source,
             test_corrupt_geometry_is_ignored,
             test_window_maximize_and_minimize,
             test_window_edge_drag_resize,
             test_window_restores_maximized_save,
             test_window_restores_custom_maximized_save,
             test_window_header_drag_is_free,
             test_pending_context_menu, test_keyboard_open,
             test_keyboard_delete, test_copy_path,
             test_row_selection, test_bulk_delete_selected,
             test_bulk_delete_reports_partial_failure,
             test_bulk_delete_confirmation,
             test_quit_waits_for_save,
             test_quit_keeps_active_trim,
             test_open_log, test_folder_menu_action,
             test_prune_cleans_stale_temp_files,
             test_manual_audio_anchor, test_direct_mux_trims_startup_audio,
             test_buffer_audio_tail_uses_device_sync,
             test_manual_audio_keep,
             test_manual_clip_uses_buffer, test_clip_segments_edges,
             test_manual_save_holds_the_save_lock,
             test_stop_keeps_video_when_rename_fails,
             test_stop_survives_temp_file_stat_race,
             test_stop_waits_for_killed_encoder,
             test_buffer_save_keeps_clip_when_rename_fails,
             test_replay_save_keeps_clip_when_rename_fails,
             test_start_recreates_record_folder,
             test_start_reports_blocked_folder,
             test_mux_mic_failure_cleans_audio,
             test_mux_failure_cleans_audio_tails,
             test_buffer_mux_timeout_still_saves_video,
             test_failed_start_stops_capture,
             test_failed_start_releases_buffer_audio_claim,
             test_buffer_failure_stops_audio,
             test_replay_off_starts_buffer,
             test_recover_buffer_stops_after_quit,
             test_replay_off_during_recording,
             test_screenshot_cleanup_failure,
             test_screenshot_runs_one_at_a_time,
             test_screenshot_recreates_shot_folder,
             test_screenshot_reports_blocked_folder,
             test_quit_waits_for_screenshot,
             test_shutdown_not_vetoed,
             test_buffer_start_reports_blocked_folder,
             test_buffer_start_is_serialized,
             test_recording_room_check,
             test_recording_path_avoids_collisions,
             test_log_rotation, test_zero_size_text,
             test_replay_text_helpers,
             test_replay_label_boundaries,
             test_folder_open_failure_is_reported,
             test_bitrate_estimate, test_bitrate_debounce,
             test_preferences_escape, test_preferences_close_flushes_pending_bitrate,
             test_clip_date,
             test_clip_date_out_of_range,
             test_missing_clip_mtime, test_duration_failure_is_not_cached,
             test_concat_quoting, test_explorer_select_args,
             test_frame_size_caps, test_pillow_security_floor,
             test_cover_rect_wide_source,
             test_trim, test_trim_failure_cleans_part,
             test_trim_survives_part_stat_race,
             test_trim_space_uses_the_focused_button,
             test_trim_mark_at_boundary_keeps_split_undoable,
             test_trim_dialog_outlives_its_row,
             test_trim_dialog_is_released_after_closing,
             test_trim_rename_failure_keeps_output,
             test_trim_path_skips_part_files,
             test_strip_cache, test_strip_frame_failures_keep_positions,
             test_strip_request_avoids_decoding_cache,
             test_corrupt_strip_cache_is_rebuilt,
             test_narrow_strip_cache_is_rebuilt,
             test_video_args, test_encoder_fallback,
             test_capture_downloads_before_nvenc, test_capture_fps,
             test_keyframe_args,
             test_closed_segments, test_segment_durations,
             test_probe_duration_rejects_invalid,
             test_audio_args, test_pcm_tail, test_audio_cut_ranges,
             test_loopback_follows_current_endpoint,
             test_buffer_audio_reopens_a_silent_stream,
             test_manual_audio_reopens_on_switch_and_stall,
             test_mic_reopens_a_stalled_stream,
             test_mic_off_closes_session_after_error,
             test_record_audio_cut,
             test_pcm_tail_cuts, test_pcm_tail_long_cut,
             test_mic_tail_ignores_the_previous_session,
             test_recycle_flags,
             test_installer_preserves_taskbar_pin,
             test_uninstall,
             test_infinite_time_is_not_fatal,
             test_time_format_rolls_over_an_hour,
             test_float_replay_lengths,
             test_zero_width_frame_is_empty,
             test_thumbnail_cache_tracks_subsecond_mtime,
             test_thumbnail_survives_a_blocked_cache_write,
             test_thumbnail_survives_a_blocked_cache_dir,
             test_pcm_tail_zero_duration_is_empty,
             test_replay_save_avoids_existing_mkv,
             test_screenshot_rename_failure_keeps_capture,
             test_screenshot_retry_never_overwrites_an_older_capture,
             test_replay_save_drops_a_vanished_segment,
             test_replay_save_survives_stat_race,
             test_mux_skips_a_vanished_segment,
             test_seek_bar_zero_length,
             test_seek_bar_value_clamps,
             test_seek_bar_leave_clears_hover,
             test_timeline_zero_length_is_stable,
             test_timeline_trim_keeps_minimum_range,
             test_short_clip_can_zoom,
             test_timeline_keep_without_split,
             test_timeline_commit_without_split,
             test_timeline_clear_without_split,
             test_preview_canvas_clears_image,
             test_preview_loader_drops_superseded_frame,
             test_cached_thumbnail_missing_source,
             test_cache_names_missing_source,
             test_prune_thumb_cache_without_cache_dir,
             test_load_strip_too_narrow_sheet,
             test_build_strip_zero_duration,
             test_build_strip_zero_size,
             test_build_strip_survives_blocked_cache_dir,
             test_build_strip_survives_unlinkable_part,
             test_replay_seconds_override,
             test_save_and_keep_segments,
             test_has_room,
             test_manual_end_time_without_start,
             test_manual_end_time_with_start,
             test_bitrate_settled_respects_stop,
             test_replay_save_recreates_replay_folder,
             test_stop_recreates_record_folder,
             test_studio_starts_with_blocked_capture_folder,
             test_replay_save_survives_unlinkable_listfile,
             test_import_survives_blocked_capture_folder,
             test_buffer_supervisor_waits_after_kill,
             test_buffer_supervisor_retries_after_repeated_failures,
             test_buffer_start_bails_when_audio_thread_lingers,
             test_stop_survives_video_stat_loss_after_has_video,
             test_stop_saves_video_when_audio_tail_fails,
             test_buffer_recording_mux_error_reports_failure,
             test_screenshot_survives_stat_race,
             test_trim_error_is_reported,
             test_failed_open_after_row_deleted_is_silent,
             test_player_stop_reaps_process_and_closes_pipe,
             test_corrupt_thumbnail_output_not_cached,
             test_send_to_phone_menu_and_bulk_button,
             test_send_worker_reports_results,
             test_transfer_progress_dialog,
             test_preferences_mobile_page,
             test_footer_phone_status_follows_pairing,
             test_auto_send_hands_clip_to_mobile,
             test_updater_release_parsing,
             test_updater_download,
             test_updater_helper_and_cleanup,
             test_update_dialog,
             test_update_ui_state,
             test_screenshot_uses_gdi_while_fragloop_is_capturing,
             test_screenshot_falls_back_to_gdi_when_duplication_busy,
             test_manual_start_waits_for_first_buffer_segment,
             test_manual_start_refuses_conflict_with_starting_buffer,
             test_buffer_supervisor_reports_unexpected_error]
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        for test in tests:
            test(root)
            print(f"ok {test.__name__}")
    print(f"{len(tests)} studio checks passed")


if __name__ == "__main__":
    main()
