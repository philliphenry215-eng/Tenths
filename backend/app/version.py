"""Application semantic version loader (works from source tree or frozen PyInstaller bundle)."""

from __future__ import annotations

import sys
from pathlib import Path


def _read_version() -> str:
    candidates: list[Path] = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidates.append(Path(getattr(sys, "_MEIPASS")) / "VERSION")
    candidates.append(Path(__file__).resolve().parents[2] / "VERSION")
    for p in candidates:
        try:
            if p.is_file():
                val = p.read_text(encoding="utf-8").strip()
                if val:
                    return val
        except OSError:
            pass
    return "1.0.0"


APP_VERSION: str = _read_version()
