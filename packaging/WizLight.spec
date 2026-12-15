# -*- mode: python ; coding: utf-8 -*-

import os
import shutil
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules


root = Path.cwd()
qt_preview = os.environ.get("WIZ_QT_PREVIEW") == "1"
sys.path.insert(0, str(root / "packaging"))
from version_tools import write_windows_version_file  # noqa: E402

# Windows file-properties version, generated from src/__init__.py at build time.
version_file = write_windows_version_file(root / "build" / "version_info.txt")
datas = [
    (str(root / "README.md"), "."),
    (str(root / "LICENSE"), "."),
    (str(root / "packaging" / "assets"), "packaging/assets"),
]
if not qt_preview:
    datas += collect_data_files("customtkinter")

hiddenimports = []
for package in (
    "PIL",
    "customtkinter",
    "pystray",
    "pywizlight",
):
    if not qt_preview or package in ("PIL", "pywizlight"):
        hiddenimports += collect_submodules(package)

optional_hiddenimports = [
    "dxcam",
    "winrt.windows.graphics.capture.interop",
    "winrt.windows.graphics.directx.direct3d11.interop",
    "mss",
    "sounddevice",
    "numpy",
]
hiddenimports += optional_hiddenimports


a = Analysis(
    [str(root / "src/gui/qt_preview.py" if qt_preview else root / "packaging/wizlight_gui_entry.py")],
    pathex=[str(root)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "pytest",
        "tests",
        "cv2",
        "matplotlib",
        "IPython",
        "jupyter",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="WizLight-Qt" if qt_preview else "WizLight",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(root / "packaging" / "assets" / "wizlight.ico"),
    version=str(version_file),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="WizLight-Qt" if qt_preview else "WizLight",
)

if qt_preview:
    launcher = "Start test profile.cmd"
    shutil.copyfile(root / "packaging" / launcher, Path(DISTPATH) / "WizLight-Qt" / launcher)
