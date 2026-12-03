# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_all, collect_submodules

# ("app/static", "app/static") recursively packages app/static/js/** and app/static/css/**.
datas = [
    ("app/static", "app/static"),
    ("assets", "assets"),
]
binaries = []
hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "clr_loader",
    "pythonnet",
    "pystray",
    "pystray._win32",
    "PIL.Image",
    "PIL.IcoImagePlugin",
]

EXCLUDED_SUBMODULE_PREFIXES = (
    "webview.platforms.cocoa",
    "webview.platforms.gtk",
    "webview.platforms.qt",
    "webview.platforms.android",
    "webview.platforms.cef",
    "webview.platforms.mshtml",
    "imapclient.tests",
    "uvicorn.supervisors",
)

def _keep_hidden(mod_name: str) -> bool:
    if any(mod_name == p or mod_name.startswith(p + ".") for p in EXCLUDED_SUBMODULE_PREFIXES):
        return False
    return not (mod_name.endswith(".tests") or ".tests." in mod_name)

for package in ("uvicorn", "webview", "imapclient"):
    try:
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
        datas += [item for item in pkg_datas if "tests" not in str(item[0]).lower()]
        binaries += pkg_binaries
        hiddenimports += [m for m in pkg_hidden if _keep_hidden(m)]
    except Exception:
        hiddenimports += [m for m in collect_submodules(package) if _keep_hidden(m)]

a = Analysis(
    ["desktop.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "pytest",
        "ruff",
        "tkinter",
        "matplotlib",
        "numpy",
        "pandas",
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
        "gi",
        "gtk",
        "objc",
        "AppKit",
        "Foundation",
        "WebKit",
        "cefpython3",
        "uvloop",
        "watchfiles",
        "PIL.ImageTk",
        "PIL.ImageQt",
        "imapclient.tests",
        "webview.platforms.cocoa",
        "webview.platforms.gtk",
        "webview.platforms.qt",
        "webview.platforms.android",
        "webview.platforms.cef",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="MailDesk",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/maildesk.ico",
    version="assets/version_info.txt",
)
