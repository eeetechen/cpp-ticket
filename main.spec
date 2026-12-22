# -*- mode: python ; coding: utf-8 -*-

import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

project_root = os.path.abspath(".")

datas = [
    ("assets/style.css", "assets"),
    ("assets/icon.png", "assets"),
    ("assets/icon.ico", "assets"),
    ("assets/icon.icns", "assets"),
    ("pyproject.toml", "."),
]
datas += collect_data_files("gradio_client")
datas += collect_data_files("gradio")
datas += collect_data_files("safehttpx")
datas += collect_data_files("groovy")

hiddenimports = []
hiddenimports += collect_submodules("app_cmd")
hiddenimports += collect_submodules("xiaomang")
hiddenimports += collect_submodules("util")

if sys.platform == "darwin":
    icon_file = os.path.abspath("assets/icon.icns")
elif sys.platform == "win32":
    icon_file = os.path.abspath("assets/icon.ico")
else:
    icon_file = None

a = Analysis(
    ["main.py"],
    pathex=[project_root],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    module_collection_mode={
        "gradio": "py",
        "gradio_client": "py",
        "safehttpx": "py",
        "groovy": "py",
    },
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="XiaomangTicket",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_file,
)

if sys.platform == "darwin":
    app = BUNDLE(
        exe,
        name="XiaomangTicket.app",
        icon=icon_file,
        bundle_identifier="com.mengmengjiang.xiaomangticket",
        info_plist={
            "CFBundleDisplayName": "小芒抢票助手",
            "CFBundleName": "小芒抢票助手",
            "LSMinimumSystemVersion": "12.0",
            "NSHighResolutionCapable": True,
        },
    )
