"""Fragloop Mobile - send clips and screenshots to a paired phone on Wi-Fi.

Stdlib only, because both Studio and the recorder engine import this module.
The Android app (android/) answers UDP discovery on port 47825 and serves
pairing and uploads over HTTP on port 47826. Nothing leaves the local network.
"""
import http.client
import json
import socket
import threading
import time
import urllib.parse
import winreg
from pathlib import Path

PROTOCOL = 1
DISCOVERY_PORT = 47825
UPLOAD_PORT = 47826
PROBE = b"FRAGLOOP_DISCOVER_V1"
CHUNK = 1 << 20
MEDIA_EXTENSIONS = (".mp4", ".mkv", ".png")
REG_PATH = r"Software\Fragloop\Studio"


class MobileError(Exception):
    """Anything that stopped a phone operation; str() is user-readable."""


class OfflineError(MobileError):
    """The phone could not be reached on the network."""


class AuthError(MobileError):
    """The phone rejected the saved pairing token."""


def _read_setting(name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH) as key:
            value, _ = winreg.QueryValueEx(key, name)
        return str(value)
    except OSError:
        return ""


def _write_setting(name, value):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_PATH) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, str(value))


def _delete_setting(name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0,
                            winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)
    except OSError:
        pass


def _valid_address(phone):
    return (isinstance(phone, dict)
            and isinstance(phone.get("id"), str) and bool(phone["id"])
            and isinstance(phone.get("name"), str)
            and isinstance(phone.get("host"), str) and bool(phone["host"])
            and isinstance(phone.get("port"), int)
            and not isinstance(phone["port"], bool)
            and 0 < phone["port"] < 65536)


def _valid_saved(phone):
    return (_valid_address(phone)
            and isinstance(phone.get("token"), str)
            and len(phone["token"]) >= 32)


def parse_phone(raw):
    """The saved phone record from its JSON string, or None."""
    if not isinstance(raw, str) or not raw:
        return None
    try:
        phone = json.loads(raw)
    except ValueError:
        return None
    return phone if _valid_saved(phone) else None


def load_phone():
    """The paired phone, or None."""
    return parse_phone(_read_setting("mobile_phone"))


def save_phone(phone):
    if not _valid_saved(phone):
        raise MobileError("Phone details are incomplete")
    _write_setting("mobile_phone", json.dumps(phone, separators=(",", ":")))


def clear_phone():
    _delete_setting("mobile_phone")


def auto_export_enabled():
    return _read_setting("mobile_auto_export").strip().lower() in (
        "1", "true", "yes")


def _parse_reply(data, host):
    try:
        reply = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(reply, dict) or reply.get("fragloop") != PROTOCOL:
        return None
    name = reply.get("name")
    phone = {"id": reply.get("id"),
             "name": name[:64] if isinstance(name, str) else "",
             "host": host, "port": reply.get("port", UPLOAD_PORT)}
    return phone if _valid_address(phone) else None


def _broadcast_targets():
    targets = ["255.255.255.255", "127.0.0.1"]
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            parts = ip.split(".")
            if len(parts) == 4 and not ip.startswith("127."):
                targets.append(".".join(parts[:3] + ["255"]))
    except OSError:
        pass
    return targets


def discover(timeout=1.5, hosts=None):
    """Look for Fragloop phones on the network (or at the given hosts)."""
    targets = _broadcast_targets() + list(hosts or ())
    found = {}
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    except OSError as e:
        raise OfflineError(f"Could not open a network socket: {e}") from e
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("", 0))
        sock.settimeout(0.2)
        for host in targets:
            try:
                sock.sendto(PROBE, (host, DISCOVERY_PORT))
            except OSError:
                pass  # no route to that interface; others still go out
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                continue
            except ConnectionResetError:
                # Windows reports ICMP port-unreachable from another probe
                # target here; the real phone may still reply afterwards.
                continue
            except OSError:
                break
            phone = _parse_reply(data, addr[0])
            if phone and phone["id"] not in found:
                found[phone["id"]] = phone
    finally:
        sock.close()
    return list(found.values())


def find(phone_id, timeout=1.5):
    for phone in discover(timeout):
        if phone["id"] == phone_id:
            return phone
    return None


def _json(data):
    try:
        value = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _error_text(status, data):
    reply = _json(data)
    message = reply.get("error") if reply else None
    if isinstance(message, str) and message:
        return message
    return f"The phone refused the request ({status})"


def _post(host, port, path, body=b"", headers=None, timeout=10):
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        try:
            conn.request("POST", path, body=body, headers=headers or {})
            resp = conn.getresponse()
            return resp.status, resp.read(65536)
        except (OSError, http.client.HTTPException) as e:
            raise OfflineError(f"Could not reach the phone at {host}:{port}") \
                from e
    finally:
        try:
            conn.close()
        except OSError:
            pass


def pair(host, port, code, pc_name, timeout=10):
    """Pair with the phone showing `code`. Returns the saved phone record."""
    code = "".join(ch for ch in str(code) if ch.isdigit())
    if len(code) != 6:
        raise MobileError("Enter the 6-digit code shown in the phone app")
    body = json.dumps({"code": code, "name": str(pc_name)[:64]}).encode()
    status, data = _post(host, port, "/pair", body,
                         {"Content-Type": "application/json"}, timeout)
    reply = _json(data) or {}
    phone = {"id": reply.get("id"), "name": reply.get("name", ""),
             "host": host, "port": port, "token": reply.get("token")}
    if status == 200 and _valid_saved(phone):
        return phone
    if status == 403:
        raise MobileError("Wrong pairing code. Check the code on the phone.")
    if status == 409:
        raise MobileError(
            "This phone is already paired. Unpair it in the phone app first.")
    raise MobileError(_error_text(status, data))


def upload(phone, path, timeout=60, progress=None):
    """Stream one clip or screenshot to the phone.

    `progress(done, total)` is called at 0%, on each whole-percent change
    while sending, and once at 100%.
    """
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in MEDIA_EXTENSIONS:
        raise MobileError(f"Can't send {path.name}: not a clip or screenshot")
    if not _valid_saved(phone):
        raise MobileError("Pair a phone first")
    try:
        size = path.stat().st_size
        fh = open(path, "rb")
    except OSError as e:
        raise MobileError(f"Can't open {path.name}: {e}") from e
    query = urllib.parse.urlencode(
        {"name": path.name, "kind": "image" if ext == ".png" else "video"})
    host, port = phone["host"], phone["port"]
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        try:
            conn.putrequest("POST", "/upload?" + query)
            conn.putheader("Authorization", "Bearer " + phone["token"])
            conn.putheader("Content-Type", "application/octet-stream")
            conn.putheader("Content-Length", str(size))
            conn.putheader("Connection", "close")
            conn.endheaders()
            sent = 0
            last_percent = -1
            if progress:
                progress(0, size)
                last_percent = 0
            while True:
                chunk = fh.read(CHUNK)
                if not chunk:
                    break
                conn.send(chunk)
                sent += len(chunk)
                if progress and size > 0:
                    percent = min(100, sent * 100 // size)
                    if percent != last_percent:
                        last_percent = percent
                        progress(sent, size)
            if progress and last_percent != 100:
                progress(size, size)
            resp = conn.getresponse()
            status, data = resp.status, resp.read(65536)
        except (OSError, http.client.HTTPException) as e:
            raise OfflineError(f"Could not reach the phone at {host}:{port}") \
                from e
    finally:
        fh.close()
        try:
            conn.close()
        except OSError:
            pass
    if status == 401:
        raise AuthError(
            "The phone no longer accepts this pairing. Pair it again.")
    if status != 200:
        raise MobileError(_error_text(status, data))


def send(phone, path, progress=None):
    """Upload with one rediscovery retry if the phone's address changed."""
    try:
        upload(phone, path, progress=progress)
        return phone
    except OfflineError as first:
        fresh = find(phone["id"])
        if not fresh or ((fresh["host"], fresh["port"])
                         == (phone["host"], phone["port"])):
            raise first
        merged = dict(phone, host=fresh["host"], port=fresh["port"])
        save_phone(merged)
        upload(merged, path, progress=progress)
        return merged


def auto_export(path, log=None):
    """Engine hook: send a just-saved file when auto-export is on.

    Runs in a daemon thread so saving is never slowed down or blocked.
    """
    if not auto_export_enabled():
        return
    path = str(path)
    threading.Thread(target=_auto_export_work, args=(path, log),
                     daemon=True).start()


def _auto_export_work(path, log):
    phone = load_phone()
    if not phone:
        if log:
            log("auto-export skipped: no phone paired")
        return
    try:
        send(phone, path)
    except MobileError as e:
        if log:
            log(f"auto-export failed ({Path(path).name}): {e}")
    else:
        if log:
            log(f"auto-export sent {Path(path).name} to "
                f"{phone.get('name') or 'phone'}")
