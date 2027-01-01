"""Headless checks for the desktop side of Fragloop Mobile.

Run: python mobiletest.py
A fake phone listens on loopback: UDP discovery plus the pairing and upload
HTTP endpoints. Nothing touches the real registry.
"""
import http.server
import json
import secrets
import socket
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

import mobile

# Never read or write the real Fragloop settings during the test.
_store = {}
mobile._read_setting = lambda name: _store.get(name, "")
mobile._write_setting = lambda name, value: _store.__setitem__(name, str(value))
mobile._delete_setting = lambda name: _store.pop(name, None)


def check(condition, message):
    if not condition:
        raise AssertionError(message)


class FakePhone:
    """A phone on loopback that speaks the Fragloop Mobile protocol."""

    def __init__(self, phone_id="pixel-8", name="Pixel 8", code="123456"):
        self.id = phone_id
        self.name = name
        self.code = code
        self.token = None
        self.received = {}
        self.pair_attempts = 0
        self._stop = threading.Event()
        self._udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._udp.bind(("127.0.0.1", mobile.DISCOVERY_PORT))
        self._udp.settimeout(0.2)
        phone = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, payload):
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                parts = urllib.parse.urlsplit(self.path)
                length = int(self.headers.get("Content-Length", "0"))
                if parts.path == "/pair":
                    phone.pair_attempts += 1
                    body = json.loads(self.rfile.read(length))
                    if phone.token:
                        self.reply(409, {"error": "Already paired"})
                    elif body.get("code") != phone.code:
                        self.reply(403, {"error": "Wrong code"})
                    else:
                        phone.token = secrets.token_hex(32)
                        self.reply(200, {"token": phone.token, "id": phone.id,
                                         "name": phone.name})
                    return
                if parts.path == "/upload":
                    # Read the body before any reply, like the phone app does:
                    # closing on unread bytes RSTs the connection on Windows.
                    data = self.rfile.read(length)
                    if self.headers.get("Authorization") != (
                            f"Bearer {phone.token}"):
                        self.reply(401, {"error": "Not paired"})
                        return
                    query = urllib.parse.parse_qs(parts.query)
                    name = query.get("name", [""])[0]
                    phone.received[name] = data
                    self.reply(200, {"ok": True})
                    return
                self.reply(404, {"error": "Not found"})

        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.http.server_address[1]
        self._threads = [
            threading.Thread(target=self._serve_udp, daemon=True),
            threading.Thread(target=self.http.serve_forever, daemon=True),
        ]
        for thread in self._threads:
            thread.start()

    def _serve_udp(self):
        while not self._stop.is_set():
            try:
                data, addr = self._udp.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                return
            if data != mobile.PROBE:
                continue
            reply = json.dumps({"fragloop": 1, "id": self.id,
                                "name": self.name, "port": self.port,
                                "paired": self.token is not None})
            try:
                self._udp.sendto(reply.encode(), addr)
            except OSError:
                pass

    def stop(self):
        self._stop.set()
        self.http.shutdown()
        self.http.server_close()
        self._udp.close()


def test_discover():
    phone = FakePhone()
    try:
        found = mobile.discover(timeout=1.2)
        match = [p for p in found if p["id"] == phone.id]
        check(len(match) == 1, f"expected one phone, got {found}")
        check(match[0]["host"] == "127.0.0.1", match[0])
        check(match[0]["port"] == phone.port, match[0])
        check(match[0]["name"] == "Pixel 8", match[0])
        only = mobile.discover(timeout=1.0, hosts=["127.0.0.1"])
        check(any(p["id"] == phone.id for p in only), "manual host probe")
    finally:
        phone.stop()


def test_malformed_discovery_reply():
    base = {"fragloop": mobile.PROTOCOL, "id": "pixel-8", "port": 47826}
    for bad in (None, 42, ["x"], {"a": 1}):
        phone = mobile._parse_reply(
            json.dumps(dict(base, name=bad)).encode(), "127.0.0.1")
        check(phone == {"id": "pixel-8", "name": "", "host": "127.0.0.1",
                        "port": 47826},
              f"non-string name {bad!r} gave {phone!r}")
    check(mobile._parse_reply(b"not json", "127.0.0.1") is None,
          "garbage reply accepted")
    long_name = mobile._parse_reply(
        json.dumps(dict(base, name="x" * 100)).encode(), "127.0.0.1")
    check(long_name and long_name["name"] == "x" * 64,
          f"name not capped: {long_name!r}")
    check(mobile._parse_reply(
        json.dumps(dict(base, name="Pixel", id=7)).encode(), "127.0.0.1")
        is None, "non-string id accepted")


def test_pairing_and_settings():
    phone = FakePhone()
    _store.clear()
    try:
        try:
            mobile.pair("127.0.0.1", phone.port, "000000", "DESKTOP")
            raise AssertionError("wrong code must fail")
        except mobile.MobileError as e:
            check("code" in str(e).lower(), str(e))
        try:
            mobile.pair("127.0.0.1", phone.port, "12", "DESKTOP")
            raise AssertionError("short code must fail")
        except mobile.MobileError as e:
            check("6-digit" in str(e), str(e))
        saved = mobile.pair("127.0.0.1", phone.port, "123 456", "DESKTOP")
        check(saved["id"] == phone.id and saved["token"] == phone.token, saved)
        mobile.save_phone(saved)
        check(mobile.load_phone() == saved, "settings roundtrip")
        try:
            mobile.pair("127.0.0.1", phone.port, "123456", "DESKTOP")
            raise AssertionError("second pairing must fail")
        except mobile.MobileError as e:
            check("already paired" in str(e).lower(), str(e))
        _store["mobile_phone"] = "{not json"
        check(mobile.load_phone() is None, "garbage setting ignored")
        _store["mobile_phone"] = json.dumps(dict(saved, token="short"))
        check(mobile.load_phone() is None, "short token rejected")
        _store["mobile_phone"] = json.dumps(dict(saved, port=True))
        check(mobile.load_phone() is None, "bool port rejected")
        mobile.clear_phone()
        check(mobile.load_phone() is None, "clear_phone")
    finally:
        phone.stop()


def test_upload(root):
    phone = FakePhone()
    try:
        saved = mobile.pair("127.0.0.1", phone.port, phone.code, "DESKTOP")
        clip = root / "clip.mp4"
        payload = secrets.token_bytes(2 * mobile.CHUNK + 12345)
        clip.write_bytes(payload)
        seen = []
        mobile.upload(saved, clip,
                      progress=lambda done, total: seen.append((done, total)))
        check(phone.received.get("clip.mp4") == payload, "clip bytes")
        check(seen[0] == (0, len(payload)), f"progress start {seen[:2]}")
        check(seen[-1] == (len(payload), len(payload)),
              f"progress end {seen[-2:]}")
        check(all(total == len(payload) for _, total in seen),
              f"progress total {seen[:3]}")
        check(all(a[0] <= b[0] for a, b in zip(seen, seen[1:])),
              f"progress went backwards: {seen}")
        percents = [done * 100 // len(payload) for done, _ in seen]
        check(len(percents) >= 3 and percents[0] == 0 and percents[-1] == 100,
              f"progress never reached 0..100: {percents}")
        check(all(a < b for a, b in zip(percents, percents[1:])),
              f"progress repeated a percent: {percents}")
        shot = root / "shot.png"
        shot.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        mobile.upload(saved, shot)
        check(phone.received.get("shot.png") == shot.read_bytes(), "png bytes")
        note = root / "note.txt"
        note.write_text("nope")
        try:
            mobile.upload(saved, note)
            raise AssertionError("unknown type must be refused locally")
        except mobile.MobileError as e:
            check("not a clip" in str(e), str(e))
        phone.token = secrets.token_hex(32)  # force a 401
        try:
            mobile.upload(saved, shot)
            raise AssertionError("stale token must raise auth error")
        except mobile.AuthError as e:
            check("Pair it again" in str(e), str(e))
        try:
            mobile.upload(dict(saved, host="127.0.0.1", port=1), clip)
            raise AssertionError("dead port must raise offline error")
        except mobile.OfflineError:
            pass
    finally:
        phone.stop()


def test_send_rediscovers_changed_port(root):
    phone = FakePhone(code="654321")
    new_port = None
    try:
        phone.token = secrets.token_hex(32)
        stale = {"id": phone.id, "name": phone.name, "host": "127.0.0.1",
                 "port": 1, "token": phone.token}
        # Swap in a second HTTP port with the same identity and token.
        old_http = phone.http
        secret_token = phone.token
        new_phone = FakePhone(phone_id=phone.id, name=phone.name, code="1")
        new_phone.token = secret_token
        new_port = new_phone.port
        phone._stop.set()
        phone._udp.close()  # only one phone answers discovery now
        phone = new_phone
        old_http.shutdown()
        old_http.server_close()
        clip = root / "again.mp4"
        clip.write_bytes(b"video-bytes")
        _store.clear()
        mobile.save_phone(stale)
        seen = []
        merged = mobile.send(
            stale, clip,
            progress=lambda done, total: seen.append((done, total)))
        check(merged["port"] == new_port, merged)
        check(mobile.load_phone()["port"] == new_port, "new address saved")
        check(phone.received.get("again.mp4") == b"video-bytes", "retry bytes")
        check(seen and seen[-1] == (len(b"video-bytes"), len(b"video-bytes")),
              f"retry progress {seen!r}")
    finally:
        phone.stop()


def test_auto_export(root):
    phone = FakePhone()
    try:
        saved = mobile.pair("127.0.0.1", phone.port, phone.code, "DESKTOP")
        mobile.save_phone(saved)
        clip = root / "auto.mp4"
        clip.write_bytes(b"auto-bytes")
        _store["mobile_auto_export"] = "false"
        mobile.auto_export(clip, lambda text: None)
        time.sleep(0.3)
        check("auto.mp4" not in phone.received, "disabled must not send")
        _store["mobile_auto_export"] = "true"
        check(mobile.auto_export_enabled(), "flag parsing")
        logs = []
        mobile.auto_export(clip, logs.append)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and "auto.mp4" not in phone.received:
            time.sleep(0.05)
        check(phone.received.get("auto.mp4") == b"auto-bytes", "auto sent")
        mobile.clear_phone()
        mobile.auto_export(clip, logs.append)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not logs:
            time.sleep(0.05)
        check(any("no phone paired" in line for line in logs), logs)
    finally:
        phone.stop()


def main():
    checks = [test_discover, test_malformed_discovery_reply,
              test_pairing_and_settings, test_upload,
              test_send_rediscovers_changed_port, test_auto_export]
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        for test in checks:
            if test.__code__.co_argcount:
                test(root)
            else:
                test()
            print(f"ok {test.__name__}")
    print(f"{len(checks)} mobile checks passed")


if __name__ == "__main__":
    main()
