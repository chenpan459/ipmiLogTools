# -*- mode: python ; coding: utf-8 -*-
"""Windows 上由 build_windows.bat 调用。

生成单个 release\\CHMC日志分析.exe，Python 和界面库都在这个文件里。
中间文件放在临时目录，不在 src\\build。
"""

import os
import sys
from pathlib import Path

from PyInstaller.config import CONF

src = Path(SPECPATH).resolve()
temp_root = os.environ.get("TEMP") or os.environ.get("TMP") or os.environ.get("TMPDIR") or "/tmp"
work = Path(temp_root) / "chmc-ops-build" / CONF["specnm"]
work.mkdir(parents=True, exist_ok=True)
CONF["workpath"] = str(work)
CONF["warnfile"] = str(work / f"warn-{CONF['specnm']}.txt")
CONF["dot-file"] = str(work / f"graph-{CONF['specnm']}.dot")
CONF["xref-file"] = str(work / f"xref-{CONF['specnm']}.html")
release = src.parent / "release"
release.mkdir(parents=True, exist_ok=True)
CONF["distpath"] = str(release)


def windows_runtime_binaries():
    """打进单个 exe。依赖扫描会故意跳过 vcruntime。"""
    if sys.platform != "win32":
        return []
    roots = [Path(sys.base_prefix), Path(getattr(sys, "_base_executable", sys.executable)).resolve().parent]
    names = [
        f"python{sys.version_info.major}{sys.version_info.minor}.dll",
        "python3.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
    ]
    found = []
    seen = set()
    for root in roots:
        for name in names:
            path = root / name
            key = name.lower()
            if key in seen or not path.is_file():
                continue
            seen.add(key)
            found.append((str(path), "."))
    return found


a = Analysis(
    [str(src / "chmc_ops.py")],
    pathex=[str(src)],
    binaries=windows_runtime_binaries(),
    datas=[
        (str(src / "assets" / "chassis.png"), "assets"),
        (str(src / "assets" / "chassis.ico"), "assets"),
        (str(src / "assets" / "icons"), "assets/icons"),
    ],
    hiddenimports=[
        "analyze",
        "analyze.log_classify",
        "analyze.ops_analyze",
        "device",
        "device.fetch",
        "device.lan_mac",
        "device.switch_upgrade",
        "winutil",
        "winutil.win_shell",
        "winutil.win_msg",
        "ui",
        "ui.app",
        "ui.theme",
        "ui.kit",
        "ui.jobs",
        "ui.log_page",
        "ui.blade_page",
        "ui.chassis_page",
        "ui.dms_page",
        "ui.upgrade_page",
        "ui.switch_page",
        "ui.mac_page",
        "ui.ssh_page",
        "paramiko",
        "paramiko.transport",
        "cryptography",
        "tkinter",
        "tkinter.constants",
        "tkinter.commondialog",
        "tkinter.dialog",
        "tkinter.filedialog",
        "tkinter.messagebox",
        "tkinter.ttk",
    ],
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
    name="CHMC日志分析",
    icon=str(src / "assets" / "chassis.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
)
