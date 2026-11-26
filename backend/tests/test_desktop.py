"""Tests for Option 1 Native Desktop App runner, FastAPI static UI serving, and local-files watching."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DIST_INDEX = _REPO_ROOT / "frontend" / "dist" / "index.html"


def test_fastapi_serves_built_spa_and_api_404(temp_db: Path) -> None:
    if not _DIST_INDEX.is_file():
        return
    with TestClient(app) as client:
        r_root = client.get("/")
        assert r_root.status_code == 200
        assert "Tenths" in r_root.text

        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        assert r_health.json()["status"] == "ok"

        r_missing_api = client.get("/api/does-not-exist")
        assert r_missing_api.status_code == 404


def test_local_files_includes_watch_metadata(temp_db: Path) -> None:
    with TestClient(app) as client:
        res = client.get("/api/local-files")
        assert res.status_code == 200
        data = res.json()
        assert data["folder"] == "Telemetry Files"
        assert isinstance(data.get("watched_folders"), list)
        if data["files"]:
            first = data["files"][0]
            assert "source_folder" in first
            assert "modified_epoch" in first
            assert isinstance(first["is_ready"], bool)


def test_desktop_app_headless_smoke(temp_db: Path) -> None:
    if not _DIST_INDEX.is_file():
        return
    env = dict(os.environ)
    env["TENTHS_DB_PATH"] = str(temp_db)
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "backend" / "desktop_app.py"), "--headless-smoke"],
        cwd=str(_REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, proc.stderr
    assert "HEADLESS_SMOKE_OK" in proc.stdout
