"""系统和窗口外壳：高分辨率、拖入目录、用系统程序打开文件。"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox


def enable_windows_dpi() -> None:
    if sys.platform != "win32":
        return
    try:
        # 不设置这个 ID 时，任务栏一直用 python.exe 或打包器默认图标。
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CHMC.LogAnalyzer")
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _spawn(command: list[str]) -> None:
    subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def choose_dropped(paths: list[str]) -> Path | None:
    files: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            return path
        if path.is_file():
            files.append(path)
    return files[0] if files else None


def install_windows_drop(widget: tk.Misc, callback) -> None:
    """Accept a folder or file dropped from Explorer onto the window.

    The system calls the window procedure on the UI thread while Tk is inside
    its message loop. Touching Tk there crashes the process, so paths are only
    queued and read back by a timer started from Tk.
    """
    if sys.platform != "win32":
        return
    try:
        from ctypes import wintypes
    except ImportError:
        return
    user32 = ctypes.windll.user32
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
    get_long = user32.GetWindowLongPtrW if is_64 else user32.GetWindowLongW
    set_long = user32.SetWindowLongPtrW if is_64 else user32.SetWindowLongW
    get_long.restype = ctypes.c_void_p
    get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    set_long.restype = ctypes.c_void_p
    set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    user32.CallWindowProcW.restype = ctypes.c_ssize_t
    user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
    query = shell32.DragQueryFileW
    query.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_wchar_p, wintypes.UINT]
    query.restype = wintypes.UINT
    shell32.DragFinish.argtypes = [wintypes.HANDLE]

    hwnd = widget.winfo_id()
    while True:
        parent = user32.GetParent(hwnd)
        if not parent:
            break
        hwnd = parent
    shell32.DragAcceptFiles(hwnd, True)
    previous = get_long(hwnd, -4)
    WM_DROPFILES = 0x0233
    pending: list[str] = []

    def read_drop(hdrop) -> list[str]:
        count = query(hdrop, 0xFFFFFFFF, None, 0)
        if count <= 0 or count > 64:
            return []
        found = []
        for index in range(count):
            length = query(hdrop, index, None, 0)
            if length <= 0 or length > 32768:
                continue
            buf = ctypes.create_unicode_buffer(length + 1)
            query(hdrop, index, buf, length + 1)
            if buf.value:
                found.append(buf.value)
        return found

    def proc(hw, msg, wp, lp):
        if msg == WM_DROPFILES:
            hdrop = int(wp)
            try:
                pending.extend(read_drop(hdrop))
            except Exception:
                pass
            try:
                shell32.DragFinish(hdrop)
            except Exception:
                pass
            return 0
        return user32.CallWindowProcW(previous, hw, msg, wp, lp)

    def poll() -> None:
        if pending:
            items = pending[:]
            pending.clear()
            try:
                callback(items)
            except Exception as exc:  # noqa: BLE001 - shown instead of killing the window
                messagebox.showerror("无法打开", str(exc))
        try:
            widget.after(200, poll)
        except tk.TclError:
            return

    wndproc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)(proc)
    widget._drop_proc = wndproc
    widget._drop_prev = previous
    widget._drop_pending = pending
    set_long(hwnd, -4, ctypes.cast(wndproc, ctypes.c_void_p))
    widget.after(200, poll)


def open_external(path: str) -> None:
    if sys.platform == "win32":
        os_start = getattr(__import__("os"), "startfile")
        os_start(path)
        return
    command = ["open", path] if sys.platform == "darwin" else ["xdg-open", path]
    _spawn(command)


def open_containing_folder(path: str) -> None:
    """Open the file's folder and select the file."""
    target = str(Path(path).expanduser().resolve())
    if sys.platform == "win32":
        _spawn(["explorer", f"/select,{target}"])
        return
    if sys.platform == "darwin":
        _spawn(["open", "-R", target])
        return
    uri = Path(target).as_uri()
    try:
        result = subprocess.run(
            [
                "dbus-send", "--session", "--type=method_call",
                "--dest=org.freedesktop.FileManager1",
                "/org/freedesktop/FileManager1",
                "org.freedesktop.FileManager1.ShowItems",
                "array:string:" + uri,
                "string:",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
        if result.returncode == 0:
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    _spawn(["xdg-open", str(Path(target).parent)])
