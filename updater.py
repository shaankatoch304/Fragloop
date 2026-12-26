"""Desktop updates from GitHub Releases.

Finds the newest non-draft, non-prerelease Windows installer, downloads it
over HTTPS, checks it against the published SHA-256, then lets a small
PowerShell helper stop this app, run the installer silently, remove the
previous version's leftovers and relaunch the new build. Settings, phone
pairing and clips are never touched.
"""
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API_URL = ("https://api.github.com/repos/shaankatoch304/Fragloop/"
           "releases?per_page=10")
ASSET_RE = re.compile(r"^Fragloop-(\d+(?:\.\d+){0,3})-win64-setup\.exe$")
VERSION_RE = re.compile(r"^\d+(?:\.\d+){0,3}$")
CHECKSUM_RE = re.compile(r"^[0-9a-fA-F]{64}$")
SUMS_NAME = "SHA256SUMS.txt"
CHUNK = 64 * 1024
TIMEOUT = 20
UNINSTALL_KEY = ("HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\"
                 "Uninstall\\{6464CB02-055E-4547-8B87-71BE26C25A94}_is1")


class UpdateError(Exception):
    """An update could not be found, downloaded or verified."""


class UpdateCancelled(Exception):
    """The user cancelled the download."""


def _data_dir():
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / "AppData" / "Local"
    return root / "Fragloop"


def updates_dir():
    return _data_dir() / "updates"


def log_path():
    return _data_dir() / "update.log"


def install_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / "AppData" / "Local"
    return root / "Programs" / "Fragloop"


def _https(url):
    try:
        parts = urllib.parse.urlsplit(str(url))
    except ValueError:
        return False
    return parts.scheme.lower() == "https" and bool(parts.netloc)


def _unlink(path):
    try:
        Path(path).unlink()
    except OSError:
        pass


def is_newer(candidate, current):
    """True when candidate is a valid version strictly newer than current."""
    if not isinstance(candidate, str) or not isinstance(current, str):
        return False
    if not VERSION_RE.match(candidate) or not VERSION_RE.match(current):
        return False
    left = [int(part) for part in candidate.split(".")]
    right = [int(part) for part in current.split(".")]
    count = max(len(left), len(right))
    left += [0] * (count - len(left))
    right += [0] * (count - len(right))
    return left > right


def parse_releases(payload):
    """Pick the newest desktop installer asset from a Releases API list."""
    if not isinstance(payload, list):
        raise UpdateError("GitHub returned an unexpected release list.")
    best = None
    for release in payload:
        if not isinstance(release, dict):
            continue
        if release.get("draft") or release.get("prerelease"):
            continue
        assets = release.get("assets")
        if not isinstance(assets, list):
            continue
        sums_url = ""
        for asset in assets:
            if (isinstance(asset, dict)
                    and asset.get("name") == SUMS_NAME
                    and _https(asset.get("browser_download_url"))):
                sums_url = str(asset["browser_download_url"])
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "")
            match = ASSET_RE.match(name)
            url = str(asset.get("browser_download_url") or "")
            if not match or not _https(url):
                continue
            try:
                size = max(0, int(asset.get("size") or 0))
            except (TypeError, ValueError):
                size = 0
            digest = str(asset.get("digest") or "").strip()
            if not digest.lower().startswith("sha256:"):
                digest = ""
            candidate = {
                "version": match.group(1),
                "url": url,
                "size": size,
                "digest": digest,
                "sums_url": sums_url,
                "filename": name,
            }
            if best is None or is_newer(candidate["version"], best["version"]):
                best = candidate
    return best


def latest(payload, current_version):
    """Return the newest release only if it is newer than current_version."""
    release = parse_releases(payload)
    if release and is_newer(release["version"], current_version):
        return release
    return None


def check(current_version, open_url=None):
    """Ask GitHub for the newest desktop release; None means up to date."""
    urlopen = open_url or urllib.request.urlopen
    request = urllib.request.Request(API_URL, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": f"Fragloop-Desktop/{current_version}",
    })
    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            body = response.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            raise UpdateError(
                "GitHub's update service is busy. Try again later.") from exc
        raise UpdateError(f"GitHub returned HTTP {exc.code}.") from exc
    except (urllib.error.URLError, OSError, http.client.HTTPException,
            TimeoutError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        raise UpdateError(f"Could not reach GitHub: {reason}") from exc
    try:
        if isinstance(body, (bytes, bytearray)):
            body = body.decode("utf-8")
        payload = json.loads(body)
    except (UnicodeDecodeError, ValueError, TypeError) as exc:
        raise UpdateError("GitHub returned an unreadable release list.") from exc
    return latest(payload, current_version)


def _expected_sha(release, open_url=None):
    digest = str(release.get("digest") or "").strip().lower()
    if digest.startswith("sha256:"):
        value = digest[7:]
        if CHECKSUM_RE.match(value):
            return value.lower()
        raise UpdateError("The update checksum is malformed.")
    sums_url = str(release.get("sums_url") or "")
    if not sums_url:
        raise UpdateError(
            "This release does not publish a checksum for the installer.")
    if not _https(sums_url):
        raise UpdateError("Refusing an insecure checksum address.")
    name = str(release.get("filename") or "")
    urlopen = open_url or urllib.request.urlopen
    request = urllib.request.Request(sums_url, headers={
        "User-Agent": "Fragloop-Desktop",
    })
    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            body = response.read()
    except (urllib.error.URLError, OSError, http.client.HTTPException,
            TimeoutError, ValueError) as exc:
        raise UpdateError("Could not fetch the update checksum.") from exc
    if isinstance(body, (bytes, bytearray)):
        try:
            body = body.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise UpdateError("The update checksum file is unreadable.") from exc
    for line in str(body).splitlines():
        parts = line.split()
        if len(parts) != 2 or not CHECKSUM_RE.match(parts[0]):
            continue
        if parts[1].lstrip("*") == name:
            return parts[0].lower()
    raise UpdateError("The update checksum file does not list this installer.")


def _remove_old_downloads(folder, keep_name):
    try:
        entries = list(folder.iterdir())
    except OSError:
        return
    for path in entries:
        name = path.name
        if name == keep_name:
            continue
        if (name.startswith("Fragloop-")
                and (name.endswith("-win64-setup.exe")
                     or name.endswith("-win64-setup.exe.part"))):
            _unlink(path)


def download(release, target_dir, progress=None, cancel=None, open_url=None):
    """Download and SHA-256-verify the release installer; return its path."""
    url = str(release.get("url") or "")
    if not _https(url):
        raise UpdateError("Refusing an insecure update URL.")
    name = str(release.get("filename") or "")
    if not ASSET_RE.match(name):
        raise UpdateError("Unexpected update filename.")
    expected = _expected_sha(release, open_url)
    folder = Path(target_dir)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise UpdateError(f"Could not create the update folder: {exc}") from exc
    _remove_old_downloads(folder, name)
    target = folder / name
    part = folder / (name + ".part")
    _unlink(part)

    try:
        expected_size = max(0, int(release.get("size") or 0))
    except (TypeError, ValueError):
        expected_size = 0
    request = urllib.request.Request(url, headers={
        "User-Agent": "Fragloop-Desktop",
        "Accept": "application/octet-stream",
    })
    urlopen = open_url or urllib.request.urlopen
    hasher = hashlib.sha256()
    done = 0
    total = expected_size
    last_percent = -1
    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            final_url = response.geturl() if hasattr(response, "geturl") else url
            if final_url and not _https(final_url):
                raise UpdateError(
                    "The update download was redirected to an insecure address.")
            headers = getattr(response, "headers", None)
            length = headers.get("Content-Length") if headers else None
            if length:
                try:
                    total = int(length)
                except (TypeError, ValueError):
                    total = expected_size
            if total <= 0:
                total = expected_size
            with open(part, "wb") as out:
                while True:
                    if cancel is not None and cancel():
                        raise UpdateCancelled()
                    chunk = response.read(CHUNK)
                    if not chunk:
                        break
                    out.write(chunk)
                    hasher.update(chunk)
                    done += len(chunk)
                    if progress is not None:
                        percent = (min(100, done * 100 // total)
                                   if total > 0 else 0)
                        if percent != last_percent:
                            last_percent = percent
                            progress(done, total)
        if cancel is not None and cancel():
            raise UpdateCancelled()
        if done <= 0:
            raise UpdateError("The update download was empty.")
        if expected_size > 0 and done != expected_size:
            raise UpdateError(
                f"The update download was incomplete ({done} of "
                f"{expected_size} bytes).")
        if hasher.hexdigest() != expected:
            raise UpdateError(
                "The update file did not match its published SHA-256 checksum.")
        os.replace(part, target)
        if progress is not None and last_percent < 100:
            progress(done, done if total <= 0 else total)
        return target
    except UpdateCancelled:
        _unlink(part)
        raise
    except UpdateError:
        _unlink(part)
        raise
    except urllib.error.HTTPError as exc:
        _unlink(part)
        raise UpdateError(
            f"GitHub returned HTTP {exc.code} while downloading the update."
        ) from exc
    except (urllib.error.URLError, OSError, http.client.HTTPException,
            TimeoutError, ValueError) as exc:
        _unlink(part)
        reason = getattr(exc, "reason", exc)
        raise UpdateError(f"Could not download the update: {reason}") from exc


def cleanup_legacy(app_dir=None):
    """Remove stale old-binary leftovers; returns the paths removed."""
    folder = Path(app_dir) if app_dir is not None else install_dir()
    removed = []
    for name in ("Fragloop.exe.old", "Fragloop.exe.prev"):
        path = folder / name
        if path.is_file():
            try:
                path.unlink()
                removed.append(path)
            except OSError:
                pass
    return removed


def _ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


_HELPER = r"""$ErrorActionPreference = 'SilentlyContinue'
$Installer = @@INSTALLER@@
$AppDir = @@APPDIR@@
$UpdateDir = @@UPDATEDIR@@
$Log = @@LOG@@
$WaitPid = @@WAITPID@@
$UninstallKey = '@@UNINSTALLKEY@@'

function Write-Log([string]$Message) {
    $line = "{0} {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Add-Content -LiteralPath $Log -Value $line -Encoding UTF8
}
Set-Content -LiteralPath $Log -Value ("Update {0}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')) -Encoding UTF8
Write-Log "Installer: $Installer"

function Get-InstallDir {
    $props = Get-ItemProperty -LiteralPath $UninstallKey -ErrorAction SilentlyContinue
    if ($props -and $props.InstallLocation) { return $props.InstallLocation.TrimEnd('\') }
    return $AppDir
}

function Stop-App([string]$Dir) {
    if (-not $Dir) { return }
    $prefix = $Dir.TrimEnd('\') + '\'
    Get-CimInstance Win32_Process -Filter "Name='Fragloop.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Get-CimInstance Win32_Process -Filter "Name='ffmpeg.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

function Remove-OldAppFiles([string]$Dir) {
    if (-not $Dir) { return }
    foreach ($name in @('Fragloop.exe.old', 'Fragloop.exe.prev')) {
        $path = Join-Path $Dir $name
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue }
    }
}

if ($WaitPid -gt 0) {
    $studio = Get-Process -Id $WaitPid -ErrorAction SilentlyContinue
    if ($studio) { [void]$studio.WaitForExit(15000) }
}
$targetDir = Get-InstallDir
Stop-App $AppDir
if ($targetDir -ne $AppDir) { Stop-App $targetDir }
Start-Sleep -Milliseconds 600
Remove-OldAppFiles $AppDir
if ($targetDir -ne $AppDir) { Remove-OldAppFiles $targetDir }

$installerProc = Start-Process -FilePath $Installer -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART' -Wait -PassThru
$exitCode = -1
if ($installerProc) { $exitCode = $installerProc.ExitCode }
Write-Log "Installer exit code: $exitCode"

Remove-Item -LiteralPath $Installer -Force -ErrorAction SilentlyContinue
if (Test-Path -LiteralPath $UpdateDir) {
    Get-ChildItem -LiteralPath $UpdateDir -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -ne 'apply-update.ps1' } |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
}
$newDir = Get-InstallDir
Remove-OldAppFiles $newDir
if ($newDir -ne $AppDir) { Remove-OldAppFiles $AppDir }
$exe = Join-Path $newDir 'Fragloop.exe'
if ($exitCode -eq 0 -and (Test-Path -LiteralPath $exe)) {
    Write-Log "Installed; launching $exe"
    Start-Process -FilePath $exe -WorkingDirectory $newDir
} else {
    Write-Log "Update failed; restarting previous app"
    $old = Join-Path $AppDir 'Fragloop.exe'
    if (Test-Path -LiteralPath $old) { Start-Process -FilePath $old -WorkingDirectory $AppDir }
}
Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue
"""


def write_helper(installer, app_dir, update_dir=None, log_file=None,
                 wait_pid=None):
    """Write the detached PowerShell updater and return its path."""
    installer = Path(installer).resolve()
    app_dir = Path(app_dir).resolve()
    folder = Path(update_dir) if update_dir is not None else updates_dir()
    log = Path(log_file) if log_file is not None else log_path()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        log.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise UpdateError(f"Could not prepare the update folder: {exc}") from exc
    script = folder / "apply-update.ps1"
    body = (_HELPER.replace("@@INSTALLER@@", _ps_quote(installer))
            .replace("@@APPDIR@@", _ps_quote(app_dir))
            .replace("@@UPDATEDIR@@", _ps_quote(folder))
            .replace("@@LOG@@", _ps_quote(log))
            .replace("@@WAITPID@@", str(max(0, int(wait_pid or 0))))
            .replace("@@UNINSTALLKEY@@",
                     UNINSTALL_KEY.replace("'", "''")))
    try:
        # PowerShell 5 reads UTF-8 only when it has a BOM (Unicode paths).
        script.write_text(body, encoding="utf-8-sig")
    except OSError as exc:
        raise UpdateError(f"Could not write the update helper: {exc}") from exc
    return script


def apply_update(installer, app_dir=None, wait_pid=None, update_dir=None,
                 log_file=None):
    """Start the detached helper that installs, cleans up and relaunches."""
    installer = Path(installer)
    if not installer.is_file():
        raise UpdateError("The downloaded update file is missing.")
    target = Path(app_dir) if app_dir is not None else install_dir()
    script = write_helper(
        installer, target, update_dir=update_dir, log_file=log_file,
        wait_pid=os.getpid() if wait_pid is None else wait_pid)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
             "-File", str(script)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True, creationflags=flags)
    except OSError as exc:
        raise UpdateError(f"Could not start the update installer: {exc}") from exc
    return script
