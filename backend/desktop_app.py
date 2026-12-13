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
if not getattr(sys, "frozen", False) and str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

import uvicorn  # noqa: E402
from app.main import create_app  # noqa: E402
from app.version import APP_VERSION  # noqa: E402


def _bundle_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS"))
    return _REPO_ROOT


def _user_data_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Tenths"
    return _REPO_ROOT / "data"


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
    """Attach a log stream under user data dir when pythonw.exe / frozen EXE runs without a console."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    log_path = _user_data_dir() / "desktop_app.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fh = open(log_path, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log_fh
    if sys.stderr is None:
        sys.stderr = log_fh


_APP_USER_MODEL_ID = "Tenths.iRacing.SetupSimulator"


def _set_windows_app_id() -> None:
    """Assign Tenths its own Windows AppUserModelID so the taskbar uses Tenths' icon instead of pythonw.exe."""
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(_APP_USER_MODEL_ID)
    except Exception:
        pass


def _apply_win32_window_icons(window: object, icon_path: str, icon_handles: list[int]) -> None:
    """Apply crisp small (16px titlebar) and big (48px taskbar/Alt-Tab) Win32 icons directly to the HWND."""
    if os.name != "nt" or not icon_path or not os.path.isfile(icon_path):
        return
    try:
        import ctypes

        native = getattr(window, "native", None)
        handle_obj = getattr(native, "Handle", None)
        if handle_obj is None:
            return
        hwnd = int(handle_obj.ToInt64())
        if not hwnd:
            return

        user32 = ctypes.windll.user32
        user32.LoadImageW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.SendMessageW.restype = ctypes.c_ssize_t

        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1

        h_small = user32.LoadImageW(None, icon_path, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        h_big = user32.LoadImageW(None, icon_path, IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
        if h_small:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, h_small)
            icon_handles.append(int(h_small))
        if h_big:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, h_big)
            icon_handles.append(int(h_big))
    except Exception:
        pass


def _destroy_win32_icons(icon_handles: list[int]) -> None:
    if os.name != "nt" or not icon_handles:
        return
    try:
        import ctypes

        user32 = ctypes.windll.user32
        user32.DestroyIcon.argtypes = [ctypes.c_void_p]
        for h in icon_handles:
            if h:
                user32.DestroyIcon(ctypes.c_void_p(h))
        icon_handles.clear()
    except Exception:
        pass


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
    icon_handles: list[int] = []

    try:
        _set_windows_app_id()
        dist_dir = _bundle_root() / "frontend" / "dist"
        dist_index = dist_dir / "index.html"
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

        storage_dir = _user_data_dir() / "webview_cache"
        storage_dir.mkdir(parents=True, exist_ok=True)

        icon_candidates = (
            _bundle_root() / "frontend" / "dist" / "favicon.ico",
            _bundle_root() / "frontend" / "public" / "favicon.ico",
        )
        icon_path = next((str(p) for p in icon_candidates if p.is_file()), None)

        window = webview.create_window(
            title=f"Tenths v{APP_VERSION} — iRacing Setup Engineer & Telemetry Simulator",
            url=f"{base_url}/",
            width=1480,
            height=940,
            min_size=(1024, 680),
            background_color="#0B0D12",
        )
        if window is not None and icon_path is not None:
            window.events.shown += lambda: _apply_win32_window_icons(window, icon_path, icon_handles)
        webview.start(
            gui="edgechromium",
            private_mode=False,
            storage_path=str(storage_dir),
            icon=icon_path,
        )
        return 0
    except Exception as exc:
        if args.headless_smoke:
            raise
        if sys.stderr is not None:
            traceback.print_exc(file=sys.stderr)
        _notify_user_error(f"{exc}\n\nDetails saved to {_user_data_dir() / 'desktop_app.log'}")
        return 1
    finally:
        _destroy_win32_icons(icon_handles)
        if server is not None:
            server.should_exit = True
        if server_thread is not None:
            server_thread.join(timeout=5.0)


if __name__ == "__main__":
    raise SystemExit(main())
