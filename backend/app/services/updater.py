"""In-app GitHub Releases auto-updater with SHA-256 verification and silent Inno Setup upgrade."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from app.version import APP_VERSION

GITHUB_REPO = "philliphenry215-eng/Tenths"
GITHUB_LATEST_RELEASE_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases"
_ALLOWED_DOWNLOAD_HOSTS = {
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}
_CACHE_TTL_SEC = 900.0
_SEMVER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")
_SHA256_LINE_RE = re.compile(r"^\s*([0-9a-fA-F]{64})\s+\*?([^\r\n]+?)\s*$")

_LOCK = threading.Lock()
_LAST_CHECK_TS: float = 0.0
_LAST_CHECK_RES: dict[str, Any] | None = None
_DOWNLOAD_STATE: dict[str, Any] = {
    "state": "idle",  # idle | downloading | verifying | ready | installing | error
    "version": None,
    "downloaded_bytes": 0,
    "total_bytes": 0,
    "progress_pct": 0.0,
    "sha256": None,
    "checksum_verified": False,
    "downloaded_path": None,
    "error": None,
}


def parse_semver(raw: str) -> tuple[int, int, int]:
    """Parse vX.Y.Z or X.Y.Z into an integer tuple."""
    m = _SEMVER_RE.search(str(raw or ""))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def is_newer_version(latest: str, current: str) -> bool:
    """Return True strictly when latest > current by semantic version."""
    return parse_semver(latest) > parse_semver(current)


def _is_allowed_download_url(url: str) -> bool:
    if not url:
        return False
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower()
    return host in _ALLOWED_DOWNLOAD_HOSTS


def _parse_sha256sums(text: str) -> dict[str, str]:
    """Parse `SHA256SUMS.txt` lines into {basename_lower: sha256_hex_lower}."""
    out: dict[str, str] = {}
    for line in str(text or "").splitlines():
        m = _SHA256_LINE_RE.match(line)
        if not m:
            continue
        digest = m.group(1).lower()
        fname = Path(m.group(2).strip()).name.lower()
        out[fname] = digest
    return out


def check_for_updates(
    force: bool = False,
    current_version: str | None = None,
) -> dict[str, Any]:
    """Check GitHub Releases for a newer Tenths Windows installer without raising if offline."""
    global _LAST_CHECK_TS, _LAST_CHECK_RES
    cur_ver = (current_version or APP_VERSION).lstrip("v").strip()
    now = time.monotonic()

    with _LOCK:
        if (
            not force
            and _LAST_CHECK_RES is not None
            and (now - _LAST_CHECK_TS) < _CACHE_TTL_SEC
            and _LAST_CHECK_RES.get("current_version") == cur_ver
        ):
            return dict(_LAST_CHECK_RES)

    base_payload: dict[str, Any] = {
        "status": "ok",
        "current_version": cur_ver,
        "latest_version": cur_ver,
        "update_available": False,
        "release_name": None,
        "release_notes": "",
        "published_at": None,
        "release_url": GITHUB_RELEASES_PAGE_URL,
        "installer_name": None,
        "installer_url": None,
        "installer_size_bytes": None,
        "checksum_url": None,
        "is_installed_exe": bool(getattr(sys, "frozen", False)),
        "error": None,
    }

    try:
        resp = httpx.get(
            GITHUB_LATEST_RELEASE_URL,
            timeout=6.0,
            follow_redirects=True,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"Tenths/{cur_ver}",
            },
        )
    except httpx.HTTPError as exc:
        return {
            **base_payload,
            "status": "offline",
            "error": f"Could not reach GitHub Releases ({exc.__class__.__name__}).",
        }

    if resp.status_code == 404:
        res = {**base_payload, "status": "ok"}
        with _LOCK:
            _LAST_CHECK_TS = now
            _LAST_CHECK_RES = dict(res)
        return res

    if resp.status_code != 200:
        return {
            **base_payload,
            "status": "error",
            "error": f"GitHub Releases returned HTTP {resp.status_code}.",
        }

    data = resp.json()
    tag = str(data.get("tag_name") or "").strip()
    latest_ver = tag.lstrip("v").strip() or cur_ver
    update_avail = is_newer_version(latest_ver, cur_ver)

    assets = data.get("assets") if isinstance(data.get("assets"), list) else []
    installer_asset: dict[str, Any] | None = None
    checksum_asset: dict[str, Any] | None = None
    for a in assets:
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or "")
        low = name.lower()
        if low.startswith("tenths-setup-") and low.endswith(".exe"):
            installer_asset = a
        elif low == "sha256sums.txt":
            checksum_asset = a

    installer_url = str(installer_asset.get("browser_download_url") or "") if installer_asset else None
    checksum_url = str(checksum_asset.get("browser_download_url") or "") if checksum_asset else None

    res = {
        **base_payload,
        "status": "ok",
        "latest_version": latest_ver,
        "update_available": bool(update_avail and installer_url and _is_allowed_download_url(installer_url)),
        "release_name": str(data.get("name") or f"Tenths v{latest_ver}"),
        "release_notes": str(data.get("body") or "").strip(),
        "published_at": data.get("published_at"),
        "release_url": str(data.get("html_url") or GITHUB_RELEASES_PAGE_URL),
        "installer_name": str(installer_asset.get("name")) if installer_asset else None,
        "installer_url": installer_url,
        "installer_size_bytes": int(installer_asset.get("size") or 0) if installer_asset else None,
        "checksum_url": checksum_url,
    }
    with _LOCK:
        _LAST_CHECK_TS = now
        _LAST_CHECK_RES = dict(res)
    return res


def get_update_status() -> dict[str, Any]:
    """Return thread-safe snapshot of current download/install state."""
    with _LOCK:
        return dict(_DOWNLOAD_STATE)


def _download_worker(
    *,
    installer_url: str,
    installer_name: str,
    latest_version: str,
    expected_size: int,
    checksum_url: str | None,
) -> None:
    updates_dir = Path(tempfile.gettempdir()) / "TenthsUpdates"
    updates_dir.mkdir(parents=True, exist_ok=True)
    safe_name = Path(installer_name).name
    dest_path = updates_dir / safe_name

    try:
        expected_sha: str | None = None
        if checksum_url and _is_allowed_download_url(checksum_url):
            cs_resp = httpx.get(
                checksum_url,
                timeout=10.0,
                follow_redirects=True,
                headers={"User-Agent": f"Tenths/{APP_VERSION}"},
            )
            if cs_resp.status_code == 200:
                sums = _parse_sha256sums(cs_resp.text)
                expected_sha = sums.get(safe_name.lower())

        hasher = hashlib.sha256()
        downloaded = 0
        with httpx.stream(
            "GET",
            installer_url,
            timeout=60.0,
            follow_redirects=True,
            headers={"User-Agent": f"Tenths/{APP_VERSION}"},
        ) as stream:
            if stream.status_code != 200:
                raise RuntimeError(f"Download failed with HTTP {stream.status_code}.")
            total = int(stream.headers.get("content-length") or expected_size or 0)
            with _LOCK:
                _DOWNLOAD_STATE["total_bytes"] = total

            with open(dest_path, "wb") as fh:
                for chunk in stream.iter_bytes(chunk_size=65536):
                    if not chunk:
                        continue
                    fh.write(chunk)
                    hasher.update(chunk)
                    downloaded += len(chunk)
                    pct = round(min(99.5, (downloaded / total) * 100.0), 1) if total > 0 else 0.0
                    with _LOCK:
                        _DOWNLOAD_STATE["downloaded_bytes"] = downloaded
                        _DOWNLOAD_STATE["progress_pct"] = pct

        with _LOCK:
            _DOWNLOAD_STATE["state"] = "verifying"

        actual_sha = hasher.hexdigest().lower()
        verified = False
        if expected_sha is not None:
            if actual_sha != expected_sha:
                try:
                    dest_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise RuntimeError(
                    f"Checksum mismatch for {safe_name} (expected {expected_sha[:12]}..., got {actual_sha[:12]}...)."
                )
            verified = True

        with _LOCK:
            _DOWNLOAD_STATE.update(
                {
                    "state": "ready",
                    "version": latest_version,
                    "downloaded_bytes": downloaded,
                    "total_bytes": max(downloaded, _DOWNLOAD_STATE.get("total_bytes") or 0),
                    "progress_pct": 100.0,
                    "sha256": actual_sha,
                    "checksum_verified": verified,
                    "downloaded_path": str(dest_path),
                    "error": None,
                }
            )
    except Exception as exc:
        with _LOCK:
            _DOWNLOAD_STATE.update(
                {
                    "state": "error",
                    "error": str(exc),
                }
            )


def start_update_download(sync: bool = False) -> dict[str, Any]:
    """Start downloading the latest installer in a background daemon thread (or synchronously in tests)."""
    with _LOCK:
        cur_state = _DOWNLOAD_STATE.get("state")
        if cur_state in ("downloading", "verifying"):
            return dict(_DOWNLOAD_STATE)

    info = check_for_updates(force=True)
    if not info.get("update_available"):
        raise ValueError(info.get("error") or "No newer release with a Windows installer is available yet.")

    installer_url = str(info.get("installer_url") or "")
    installer_name = str(info.get("installer_name") or f"Tenths-Setup-v{info['latest_version']}.exe")
    if not _is_allowed_download_url(installer_url):
        raise ValueError("Installer URL failed origin security check.")

    checksum_url = info.get("checksum_url")
    if checksum_url and not _is_allowed_download_url(str(checksum_url)):
        checksum_url = None

    with _LOCK:
        _DOWNLOAD_STATE.update(
            {
                "state": "downloading",
                "version": info["latest_version"],
                "downloaded_bytes": 0,
                "total_bytes": int(info.get("installer_size_bytes") or 0),
                "progress_pct": 0.0,
                "sha256": None,
                "checksum_verified": False,
                "downloaded_path": None,
                "error": None,
            }
        )

    kwargs = {
        "installer_url": installer_url,
        "installer_name": installer_name,
        "latest_version": str(info["latest_version"]),
        "expected_size": int(info.get("installer_size_bytes") or 0),
        "checksum_url": str(checksum_url) if checksum_url else None,
    }
    if sync:
        _download_worker(**kwargs)
    else:
        t = threading.Thread(target=_download_worker, kwargs=kwargs, name="tenths-updater-dl", daemon=True)
        t.start()
    return get_update_status()


def install_downloaded_update(auto_exit_if_frozen: bool = True) -> dict[str, Any]:
    """Launch the downloaded Inno Setup installer silently and exit frozen app so it upgrades & relaunches."""
    with _LOCK:
        st = dict(_DOWNLOAD_STATE)

    if st.get("state") != "ready" or not st.get("downloaded_path"):
        raise ValueError("No verified installer download is ready yet.")

    exe_path = Path(str(st["downloaded_path"]))
    if not exe_path.is_file():
        raise ValueError("Downloaded installer file is missing.")

    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)

    subprocess.Popen(
        [str(exe_path), "/SILENT", "/CLOSEAPPLICATIONS", "/NORESTART"],
        creationflags=flags,
        close_fds=True,
    )

    with _LOCK:
        _DOWNLOAD_STATE["state"] = "installing"

    is_frozen = bool(getattr(sys, "frozen", False))
    will_exit = bool(auto_exit_if_frozen and is_frozen)
    if will_exit:
        timer = threading.Timer(0.8, os._exit, args=(0,))
        timer.daemon = True
        timer.start()

    return {
        "launched": True,
        "exiting": will_exit,
        "installer_path": str(exe_path),
    }
