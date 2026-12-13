# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Tenths Windows Desktop Application (onedir)."""

from __future__ import annotations

import os
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

REPO_ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
BACKEND_DIR = os.path.join(REPO_ROOT, "backend")
DIST_FRONTEND = os.path.join(REPO_ROOT, "frontend", "dist")
VERSION_FILE = os.path.join(REPO_ROOT, "VERSION")
ICON_FILE = os.path.join(REPO_ROOT, "frontend", "public", "favicon.ico")

datas = [
    (DIST_FRONTEND, os.path.join("frontend", "dist")),
    (VERSION_FILE, "."),
]
datas += collect_data_files("webview")

hiddenimports = (
    collect_submodules("app")
    + [
        "uvicorn.logging",
        "uvicorn.loops",
        "uvicorn.loops.auto",
        "uvicorn.protocols",
        "uvicorn.protocols.http",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.protocols.websockets",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan",
        "uvicorn.lifespan.on",
        "webview.platforms.edgechromium",
        "clr",
        "scipy.linalg",
        "scipy.special._cdflib",
        "yaml",
        "multipart",
        "python_multipart",
    ]
)

a = Analysis(
    [os.path.join(BACKEND_DIR, "desktop_app.py")],
    pathex=[BACKEND_DIR],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Tenths",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=ICON_FILE if os.path.isfile(ICON_FILE) else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Tenths",
)
