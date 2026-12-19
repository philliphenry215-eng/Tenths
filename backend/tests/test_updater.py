"""Tests for GitHub Releases in-app auto-updater, semver check, SHA-256 verification & API routes."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.main import app
from app.services import updater


def test_semver_and_url_security_checks() -> None:
    assert updater.parse_semver("v1.0.1") == (1, 0, 1)
    assert updater.parse_semver("1.10.2") == (1, 10, 2)
    assert updater.is_newer_version("v1.0.1", "1.0.0") is True
    assert updater.is_newer_version("1.0.10", "1.0.2") is True
    assert updater.is_newer_version("v1.0.0", "1.0.0") is False
    assert updater.is_newer_version("0.9.9", "1.0.0") is False

    assert updater._is_allowed_download_url("https://github.com/philliphenry215-eng/Tenths/releases/download/v1.0.1/Tenths-Setup-v1.0.1.exe") is True
    assert updater._is_allowed_download_url("https://objects.githubusercontent.com/some/asset.exe") is True
    assert updater._is_allowed_download_url("http://github.com/not-https.exe") is False
    assert updater._is_allowed_download_url("https://evil.example.com/Tenths-Setup.exe") is False

    sums = updater._parse_sha256sums(
        "deadbeef" * 8 + "  Tenths-Setup-v1.0.1.exe\n"
        + "cafebabe" * 8 + " *Tenths-Portable-v1.0.1-win64.zip\n"
    )
    assert sums["tenths-setup-v1.0.1.exe"] == "deadbeef" * 8
    assert sums["tenths-portable-v1.0.1-win64.zip"] == "cafebabe" * 8


def test_check_download_verify_and_routes(tmp_path: Path, monkeypatch) -> None:
    # Reset cached check state cleanly
    updater._LAST_CHECK_TS = 0.0
    updater._LAST_CHECK_RES = None

    maj, min_, pat = updater.parse_semver(updater.APP_VERSION)
    next_ver = f"{maj}.{min_}.{pat + 1}"
    next_exe = f"Tenths-Setup-v{next_ver}.exe"
    payload = b"FAKE_INNO_INSTALLER_PAYLOAD_101"
    good_sha = hashlib.sha256(payload).hexdigest()
    inst_url = f"https://github.com/philliphenry215-eng/Tenths/releases/download/v{next_ver}/{next_exe}"
    sums_url = f"https://github.com/philliphenry215-eng/Tenths/releases/download/v{next_ver}/SHA256SUMS.txt"

    class _FakeResp:
        def __init__(self, status_code: int, json_data: Any = None, text: str = ""):
            self.status_code = status_code
            self._json = json_data
            self.text = text
            self.headers: dict[str, str] = {}

        def json(self) -> Any:
            return self._json

    class _FakeStream:
        def __init__(self, data: bytes):
            self.status_code = 200
            self.headers = {"content-length": str(len(data))}
            self._data = data

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def iter_bytes(self, chunk_size: int = 65536):
            yield self._data

    def _fake_get(url: str, **_kwargs):
        if "api.github.com" in url:
            return _FakeResp(
                200,
                json_data={
                    "tag_name": f"v{next_ver}",
                    "name": f"Tenths v{next_ver}",
                    "body": "- Faster aero check",
                    "published_at": "2026-12-13T20:00:00Z",
                    "html_url": f"https://github.com/philliphenry215-eng/Tenths/releases/tag/v{next_ver}",
                    "assets": [
                        {
                            "name": next_exe,
                            "browser_download_url": inst_url,
                            "size": len(payload),
                        },
                        {
                            "name": "SHA256SUMS.txt",
                            "browser_download_url": sums_url,
                            "size": 120,
                        },
                    ],
                },
            )
        return _FakeResp(200, text=f"{good_sha}  {next_exe}\n")

    monkeypatch.setattr(updater.httpx, "get", _fake_get)
    monkeypatch.setattr(updater.httpx, "stream", lambda *_a, **_kw: _FakeStream(payload))
    monkeypatch.setattr(updater.tempfile, "gettempdir", lambda: str(tmp_path))

    info = updater.check_for_updates(force=True, current_version=updater.APP_VERSION)
    assert info["status"] == "ok"
    assert info["update_available"] is True
    assert info["latest_version"] == next_ver
    assert info["installer_name"] == next_exe

    # FastAPI endpoints reflect cached update & status
    client = TestClient(app)
    r_chk = client.get("/api/updates/check")
    assert r_chk.status_code == 200
    assert r_chk.json()["update_available"] is True

    # Synchronous download + SHA-256 verification succeeds
    st = updater.start_update_download(sync=True)
    assert st["state"] == "ready"
    assert st["checksum_verified"] is True
    assert st["sha256"] == good_sha
    assert Path(st["downloaded_path"]).is_file()

    r_st = client.get("/api/updates/status")
    assert r_st.status_code == 200
    assert r_st.json()["state"] == "ready"

    # Verify tampered SHA-256 deletes file & reports error cleanly
    updater._DOWNLOAD_STATE["state"] = "idle"
    monkeypatch.setattr(
        updater.httpx,
        "get",
        lambda url, **_kw: _fake_get(url)
        if "api.github.com" in url
        else _FakeResp(200, text=("0" * 64) + f"  {next_exe}\n"),
    )
    bad_st = updater.start_update_download(sync=True)
    assert bad_st["state"] == "error"
    assert "Checksum mismatch" in str(bad_st["error"])
    assert not (tmp_path / "TenthsUpdates" / next_exe).exists()

    # Offline network errors are handled gracefully without raising
    updater._LAST_CHECK_TS = 0.0
    updater._LAST_CHECK_RES = None

    def _offline(*_a, **_kw):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(updater.httpx, "get", _offline)
    off = updater.check_for_updates(force=True, current_version=updater.APP_VERSION)
    assert off["status"] == "offline"
    assert off["update_available"] is False
