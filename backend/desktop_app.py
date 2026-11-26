"""Native Windows desktop runner for Tenths using FastAPI + pywebview (Edge WebView2)."""

from __future__ import annotations

import argparse
import http.client
import os
import socket
import sys
import threading
import time
import traceback
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

import uvicorn  # noqa: E402
from app.main import create_app  # noqa: E402


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _local_get(port: int, path: str, timeout: float = 1.5) -> tuple[int, str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        return resp.status, body
    finally:
        conn.close()


def _wait_for_server(port: int, server_thread: threading.Thread, timeout_sec: float = 10.0) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if not server_thread.is_alive():
            raise RuntimeError("Tenths backend server stopped unexpectedly during startup.")
        try:
            status, _ = _local_get(port, "/api/health", timeout=1.0)
            if status == 200:
                return
        except (OSError, http.client.HTTPException):
            time.sleep(0.1)
    raise TimeoutError(f"Tenths backend server did not become ready on 127.0.0.1:{port} within {timeout_sec:.0f}s.")


def _ensure_stdio_for_pythonw() -> None:
    """Attach a log stream under data/ when pythonw.exe runs without a console (stdout/stderr is None)."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    log_path = _REPO_ROOT / "data" / "desktop_app.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fh = open(log_path, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log_fh
    if sys.stderr is None:
        sys.stderr = log_fh


def _notify_user_error(message: str) -> None:
    if sys.stderr is not None:
        print(f"ERROR: {message}", file=sys.stderr)
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, message, "Tenths — Launch Error", 0x10)
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    _ensure_stdio_for_pythonw()

    parser = argparse.ArgumentParser(description="Launch Tenths Desktop App")
    parser.add_argument(
        "--headless-smoke",
        action="store_true",
        help="Start local server, verify /api/health and built UI HTML, then shut down cleanly.",
    )
    args = parser.parse_args(argv)

    server: uvicorn.Server | None = None
    server_thread: threading.Thread | None = None

    try:
        dist_index = _REPO_ROOT / "frontend" / "dist" / "index.html"
        if not dist_index.is_file():
            _notify_user_error(
                f"Built dashboard not found at {dist_index}.\nRun 'npm.cmd --prefix frontend run build' first."
            )
            return 1

        port = _pick_free_port()
        base_url = f"http://127.0.0.1:{port}"
        fastapi_app = create_app()
        # Disable uvicorn's default formatter setup (calls sys.stdout.isatty()) so pythonw.exe starts cleanly
        config = uvicorn.Config(fastapi_app, host="127.0.0.1", port=port, log_level="warning", log_config=None)
        server = uvicorn.Server(config)
        server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

        server_thread = threading.Thread(target=server.run, name="tenths-uvicorn", daemon=True)
        server_thread.start()

        _wait_for_server(port, server_thread, timeout_sec=10.0)

        if args.headless_smoke:
            api_status, _ = _local_get(port, "/api/health", timeout=2.0)
            if api_status != 200:
                raise RuntimeError(f"/api/health returned {api_status}")
            ui_status, body = _local_get(port, "/", timeout=2.0)
            if ui_status != 200 or "Tenths" not in body:
                raise RuntimeError("Built UI index.html did not serve cleanly")
            print(f"HEADLESS_SMOKE_OK {base_url}")
            return 0

        import webview

        storage_dir = _REPO_ROOT / "data" / "webview_cache"
        storage_dir.mkdir(parents=True, exist_ok=True)

        webview.create_window(
            title="Tenths — iRacing Setup Engineer & Telemetry Simulator",
            url=f"{base_url}/",
            width=1480,
            height=940,
            min_size=(1024, 680),
            background_color="#0B0D12",
        )
        webview.start(
            gui="edgechromium",
            private_mode=False,
            storage_path=str(storage_dir),
        )
        return 0
    except Exception as exc:
        if args.headless_smoke:
            raise
        if sys.stderr is not None:
            traceback.print_exc(file=sys.stderr)
        _notify_user_error(f"{exc}\n\nDetails saved to data\\desktop_app.log")
        return 1
    finally:
        if server is not None:
            server.should_exit = True
        if server_thread is not None:
            server_thread.join(timeout=5.0)


if __name__ == "__main__":
    raise SystemExit(main())
