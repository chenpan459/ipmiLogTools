#!/usr/bin/env python3
"""CHMC 日志操作分析的启动入口。

    python3 src/chmc_ops.py
    ./chmc-ops

Windows 双击仓库根目录的 CHMC日志分析.bat。
在 Windows 上双击 build_windows.bat，生成当前目录下的
release\\CHMC日志分析.exe。运行库已经打进这一个文件。
"""

from __future__ import annotations

import argparse
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

from analyze.ops_analyze import analyze, self_test
from winutil.win_shell import enable_windows_dpi
from ui.app import DesktopApp

def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def default_log() -> Path:
    start = app_dir()
    roots = [start, *list(start.parents)[:5], Path.cwd()]
    seen: set[str] = set()
    candidates: list[Path] = []
    for root in roots:
        try:
            key = str(root.resolve())
        except OSError:
            key = str(root)
        if key in seen:
            continue
        seen.add(key)
        candidates.append(root / "AnalyzedLog" / "ipmi")
    candidates.append(Path("/home/cp/work2/ipmiLogTools/AnalyzedLog/ipmi"))
    for item in candidates:
        if item.exists():
            return item
    return candidates[0]


def install_frozen_excepthook() -> None:
    if not getattr(sys, "frozen", False):
        return
    log_path = app_dir() / "error.log"

    def hook(exc_type, exc, tb) -> None:
        import traceback
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        try:
            log_path.write_text(text, encoding="utf-8")
        except OSError:
            pass
        if not issubclass(exc_type, KeyboardInterrupt):
            try:
                messagebox.showerror("CHMC 日志分析", text[-2000:])
            except Exception:
                pass

    sys.excepthook = hook
    if hasattr(threading, "excepthook"):
        def thread_hook(args) -> None:
            hook(args.exc_type, args.exc_value, args.exc_traceback)
        threading.excepthook = thread_hook

def check(log_path: Path) -> int:
    self_test()
    print("classifier ok")
    result = analyze(log_path)
    for line in result.brief:
        print(line)
    print(f"events={len(result.events)} issues={len(result.issues)} elapsed={result.elapsed:.1f}s")
    expected = Path("/home/cp/work2/ipmiLogTools/AnalyzedLog/ipmi")
    try:
        same = log_path.is_dir() and log_path.resolve() == expected.resolve()
    except OSError:
        same = False
    if same:
        if result.line_count != 1_735_844 or result.levels.get("E") != 1:
            print(f"unexpected totals lines={result.line_count} levels={result.levels}", file=sys.stderr)
            return 1
        if result.stats.get("power_wakeup") != 479 or result.stats.get("power_sleep") != 387:
            print(f"unexpected power stats {result.stats}", file=sys.stderr)
            return 1
    return 0


def main() -> None:
    install_frozen_excepthook()
    parser = argparse.ArgumentParser(description="Windows 本机窗口分析 CHMC 日志")
    parser.add_argument("--log", default="", help="启动时分析的目录或文件")
    parser.add_argument("--check", action="store_true", help="解析自检后退出")
    args = parser.parse_args()
    chosen = Path(args.log).expanduser() if args.log else None
    if args.check:
        raise SystemExit(check(chosen or default_log()))
    enable_windows_dpi()
    root = tk.Tk()
    DesktopApp(root, chosen, auto=chosen is not None)
    root.mainloop()


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    main()
