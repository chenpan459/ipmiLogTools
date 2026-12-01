#!/usr/bin/env python3
"""CHMC 日志操作分析，Windows 本机窗口。

    python3 src/chmc_ops.py
    ./chmc-ops

Windows 双击仓库根目录的 CHMC日志分析.bat。
在 Windows 上双击 build_windows.bat，生成当前目录下的
release\\CHMC日志分析.exe。运行库已经打进这一个文件。
"""

from __future__ import annotations

import argparse
import ctypes
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ops_analyze import KEY_CATS, STATE_CATS, Analysis, analyze, query_rows, self_test

VERSION = "1.0.0"

BG = "#f4f6f8"
PANEL = "#ffffff"
PANEL2 = "#e8eef3"
LINE = "#b7c3ce"
TEXT = "#1b2430"
MUTED = "#3d4b5c"
GREEN = "#0b6a3c"
AMBER = "#8a5600"
RED = "#b42318"
BLUE = "#1d4f91"
HIT = "#ffe08a"
ON_PRIMARY = "#ffffff"

PILLS = [
    ("key", "关键操作"),
    ("power", "电源控制"),
    ("led", "定位灯"),
    ("emu", "编码卡"),
    ("fru", "FRU执行"),
    ("as", "主备"),
    ("link", "链路"),
    ("process", "进程"),
    ("psu", "电源模块"),
    ("threshold", "阈值"),
    ("state", "状态变化"),
    ("alert", "告警"),
    ("issue", "异常"),
]


def enable_windows_dpi() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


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


def count_for(cat: str, summary: dict) -> int:
    counts = summary.get("counts") or {}
    if cat == "key":
        return sum(counts.get(name, 0) for name in KEY_CATS)
    if cat == "state":
        return sum(counts.get(name, 0) for name in STATE_CATS)
    if cat == "issue":
        return summary.get("issue_count") or 0
    if cat == "alert":
        return counts.get("alert", 0)
    return counts.get(cat, 0)


def read_context(analysis: Analysis, raw_path: str, line: int, start: int, end: int) -> dict:
    path = str(Path(raw_path).expanduser().resolve())
    if path not in analysis.allowed:
        raise PermissionError("只能打开本次分析过的日志文件")
    meta = next((item for item in analysis.files if item["path"] == path), None)
    total = meta["lines"] if meta else 0
    if line < 1:
        line = 1
    if start <= 0 and end <= 0:
        start = max(1, line - 80)
        end = line + 80
    start = max(1, start)
    end = max(start, end)
    if end - start > 2000:
        end = start + 2000
    rows = []
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for number, text in enumerate(handle, 1):
            if number < start:
                continue
            if number > end:
                break
            rows.append({"n": number, "text": text.rstrip("\n")})
            total = max(total, number)
    return {
        "path": path,
        "file": Path(path).name,
        "line": line,
        "start": start,
        "end": rows[-1]["n"] if rows else start,
        "total": total,
        "rows": rows,
    }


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


class Analyzer:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.state = "idle"
        self.message = ""
        self.error = ""
        self.job = 0
        self.analysis: Analysis | None = None

    def start(self, raw_path: str) -> None:
        path = str(Path(raw_path).expanduser())
        with self.lock:
            self.job += 1
            job = self.job
            self.state = "running"
            self.message = "正在分析…"
            self.error = ""
        threading.Thread(target=self._run, args=(path, job), daemon=True).start()

    def _run(self, path: str, job: int) -> None:
        try:
            def progress(text: str) -> None:
                with self.lock:
                    if self.job == job:
                        self.message = text

            progress(f"正在分析 {path}")
            result = analyze(path, progress=progress)
            with self.lock:
                if self.job != job:
                    return
                self.analysis = result
                self.state = "ready"
                self.message = f"分析完成，用时 {result.elapsed:.1f} 秒"
                self.error = ""
        except Exception as exc:  # noqa: BLE001 - shown in the window
            with self.lock:
                if self.job != job:
                    return
                self.state = "error"
                self.error = str(exc)
                self.message = "分析失败"

    def snapshot(self) -> tuple[str, str, str, Analysis | None]:
        with self.lock:
            return self.state, self.message, self.error, self.analysis


class DesktopApp:
    def __init__(self, root: tk.Tk, log_path: Path | None, auto: bool) -> None:
        self.root = root
        self.engine = Analyzer()
        self.log_path = log_path
        self.summary: dict | None = None
        self.cat = "key"
        self.group = False
        self.offset = 0
        self.limit = 100
        self.total = 0
        self.row_by_iid: dict[str, dict] = {}
        self.log_state: dict | None = None
        self._search_job: str | None = None
        self.tree: ttk.Treeview | None = None
        self.ui_font = ("Microsoft YaHei UI", 10) if sys.platform == "win32" else ("TkDefaultFont", 10)
        self.mono = ("Consolas", 10) if sys.platform == "win32" else ("TkFixedFont", 10)

        root.title(f"CHMC 日志操作分析 {VERSION}")
        root.geometry("1280x820")
        root.minsize(960, 640)
        root.configure(bg=BG)
        root.option_add("*Font", self.ui_font)
        self._style()
        self._build()
        if auto and log_path is not None and log_path.exists():
            self.analyze(str(log_path))
        else:
            self.status_var.set("选择目录或文件，也可以把目录拖到窗口")
            self.path_var.set("")
        install_windows_drop(root, self.accept_dropped)

    def _style(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(".", background=BG, foreground=TEXT, bordercolor=LINE, font=self.ui_font)
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, rowheight=28, borderwidth=0, font=self.ui_font)
        style.configure("Treeview.Heading", background="#e7eef5", foreground=TEXT, relief="flat", font=self.ui_font)
        style.map("Treeview", background=[("selected", "#d7e6f8")], foreground=[("selected", TEXT)])
        style.configure("TCombobox", fieldbackground=PANEL, background=PANEL, foreground=TEXT, arrowcolor=TEXT)
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", PANEL)],
            foreground=[("readonly", TEXT)],
            selectbackground=[("readonly", "#d7e6f8")],
            selectforeground=[("readonly", TEXT)],
        )
        style.configure("Vertical.TScrollbar", background=PANEL2, troughcolor=BG, bordercolor=BG, arrowcolor=TEXT)
        style.configure("Horizontal.TScrollbar", background=PANEL2, troughcolor=BG, bordercolor=BG, arrowcolor=TEXT)

    def _button(self, parent, text, command, primary=False) -> tk.Button:
        if primary:
            bg, fg, active = GREEN, ON_PRIMARY, "#0e8550"
        else:
            bg, fg, active = PANEL, TEXT, "#e4ebf2"
        return tk.Button(
            parent, text=text, command=command, bg=bg, fg=fg, font=self.ui_font,
            activebackground=active, activeforeground=fg, relief="flat", bd=0, padx=12, pady=6,
            highlightthickness=1, highlightbackground=LINE, highlightcolor=GREEN,
            disabledforeground="#5c6b7c",
        )

    def _build(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(3, weight=1)

        header = tk.Frame(self.root, bg=PANEL, padx=12, pady=10, highlightthickness=1, highlightbackground=LINE)
        header.grid(row=0, column=0, sticky="ew")
        tk.Label(header, text="CHMC 日志操作分析", bg=PANEL, fg=TEXT, font=(self.ui_font[0], 13, "bold")).pack(side="left")
        self.path_var = tk.StringVar()
        tk.Label(header, textvariable=self.path_var, bg=PANEL, fg=MUTED, anchor="w").pack(side="left", fill="x", expand=True, padx=12)
        self.status_var = tk.StringVar(value="")
        tk.Label(header, textvariable=self.status_var, bg=PANEL, fg=MUTED).pack(side="left", padx=8)
        self._button(header, "选择目录", self.pick_dir).pack(side="left", padx=4)
        self._button(header, "选择文件", self.pick_file).pack(side="left")

        self.cards = tk.Frame(self.root, bg=BG, padx=12, pady=8)
        self.cards.grid(row=1, column=0, sticky="ew")
        self.pills = tk.Frame(self.root, bg=BG, padx=12, pady=4)
        self.pills.grid(row=2, column=0, sticky="ew")

        body = tk.PanedWindow(self.root, orient=tk.HORIZONTAL, bg=LINE, sashwidth=6, sashrelief="flat")
        body.grid(row=3, column=0, sticky="nsew")
        left = tk.Frame(body, bg=BG)
        right = tk.Frame(body, bg=PANEL)
        body.add(left, minsize=360, stretch="always")
        body.add(right, minsize=360, stretch="always")

        def split_even() -> None:
            width = body.winfo_width()
            if width <= 1:
                body.after(50, split_even)
                return
            body.sash_place(0, width // 2, 1)

        body.after_idle(split_even)

        tools = tk.Frame(left, bg=BG, padx=8, pady=8)
        tools.pack(fill="x")
        self.pager_var = tk.StringVar(value="")
        self._button(tools, "下一页", self.next_page).pack(side="right", padx=(2, 0))
        self._button(tools, "上一页", self.prev_page).pack(side="right", padx=2)
        tk.Label(tools, textvariable=self.pager_var, bg=BG, fg=MUTED).pack(side="right", padx=6)
        self.query_var = tk.StringVar()
        self.query_var.trace_add("write", self._on_search)
        tk.Entry(
            tools, textvariable=self.query_var, bg=PANEL, fg=TEXT, insertbackground=TEXT,
            relief="flat", width=16, highlightthickness=1, highlightbackground=LINE, highlightcolor=GREEN,
        ).pack(side="left", padx=(0, 6), ipady=4)
        self.file_var = tk.StringVar(value="全部文件")
        self.file_box = ttk.Combobox(tools, textvariable=self.file_var, state="readonly", width=12)
        self.file_box["values"] = ("全部文件",)
        self.file_box.pack(side="left", padx=4)
        self.file_box.bind("<<ComboboxSelected>>", lambda _e: self.reload(reset=True))
        self.order_var = tk.StringVar(value="从早到晚")
        order = ttk.Combobox(tools, textvariable=self.order_var, state="readonly", width=10, values=("从早到晚", "从晚到早"))
        order.pack(side="left", padx=4)
        order.bind("<<ComboboxSelected>>", lambda _e: self.reload(reset=True))
        self.detail_btn = self._button(tools, "展开明细", self.toggle_detail)

        self.table_frame = tk.Frame(left, bg=BG)
        self.table_frame.pack(fill="both", expand=True)

        log_head = tk.Frame(right, bg=PANEL, padx=8, pady=8, highlightthickness=1, highlightbackground=LINE)
        log_head.pack(fill="x")
        titles = tk.Frame(log_head, bg=PANEL)
        titles.pack(side="left", fill="x", expand=True)
        self.log_title = tk.StringVar(value="日志原文")
        self.log_path_var = tk.StringVar(value="点击左侧一条分析结果，打开对应日志并定位到那一行。")
        tk.Label(titles, textvariable=self.log_title, bg=PANEL, fg=TEXT, anchor="w", font=(self.ui_font[0], 11, "bold")).pack(fill="x")
        tk.Label(titles, textvariable=self.log_path_var, bg=PANEL, fg=MUTED, anchor="w").pack(fill="x")
        self.earlier_btn = self._button(log_head, "更早", lambda: self.extend_log(-200, 0))
        self.later_btn = self._button(log_head, "更晚", lambda: self.extend_log(0, 200))
        self.jump_btn = self._button(log_head, "定位", self.jump_hit)
        self.open_btn = self._button(log_head, "系统打开", self.system_open)
        self.open_btn.configure(bg="#d5dbe2", activebackground="#c5ced6")
        self.folder_btn = self._button(log_head, "打开目录", self.open_folder)
        self.folder_btn.configure(bg="#d5dbe2", activebackground="#c5ced6")
        for button in (self.open_btn, self.folder_btn, self.jump_btn, self.later_btn, self.earlier_btn):
            button.pack(side="right", padx=3)
        self._set_log_buttons(False)

        log_wrap = tk.Frame(right, bg=PANEL)
        log_wrap.pack(fill="both", expand=True)
        self.log = tk.Text(
            log_wrap, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
            wrap="none", font=self.mono, padx=8, pady=6,
        )
        ybar = ttk.Scrollbar(log_wrap, orient="vertical", command=self.log.yview)
        xbar = ttk.Scrollbar(log_wrap, orient="horizontal", command=self.log.xview)
        self.log.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        self.log.grid(row=0, column=0, sticky="nsew")
        ybar.grid(row=0, column=1, sticky="ns")
        xbar.grid(row=1, column=0, sticky="ew")
        log_wrap.rowconfigure(0, weight=1)
        log_wrap.columnconfigure(0, weight=1)
        self.log.tag_configure("hit", background=HIT, foreground=TEXT)
        self.log.tag_configure("muted", foreground="#4e5d6e")
        self.log.configure(state="disabled")

        brief = tk.Frame(self.root, bg=BG, padx=12)
        brief.grid(row=4, column=0, sticky="ew")
        self._button(brief, "分析说明", self.toggle_brief).pack(side="left", pady=6)
        self.brief = tk.Text(brief, height=7, bg=PANEL, fg=TEXT, relief="flat", wrap="word", font=self.ui_font)
        self.brief.configure(state="disabled")

    def toggle_brief(self) -> None:
        if self.brief.winfo_ismapped():
            self.brief.pack_forget()
        else:
            self.brief.pack(side="left", fill="x", expand=True, padx=8, pady=6)

    def initial_dir(self) -> str:
        if self.summary and self.summary.get("root"):
            return self.summary["root"]
        if self.log_path is not None and self.log_path.is_dir():
            return str(self.log_path)
        if self.log_path is not None and self.log_path.parent.exists():
            return str(self.log_path.parent)
        return str(Path.home())

    def accept_dropped(self, paths: list[str]) -> None:
        chosen = choose_dropped(paths)
        if chosen is None:
            messagebox.showwarning("无法打开", "请把日志目录拖到窗口上")
            return
        self.log_path = chosen
        self.analyze(str(chosen))

    def pick_dir(self) -> None:
        chosen = filedialog.askdirectory(title="选择日志目录", initialdir=self.initial_dir())
        if chosen:
            self.analyze(chosen)

    def pick_file(self) -> None:
        chosen = filedialog.askopenfilename(
            title="选择日志文件",
            initialdir=self.initial_dir(),
            filetypes=[("日志", "*.log *.log.* *"), ("全部文件", "*.*")],
        )
        if chosen:
            self.analyze(chosen)

    def analyze(self, path: str) -> None:
        self.cat = "key"
        self.group = False
        self.offset = 0
        self.summary = None
        self.status_var.set("正在分析…")
        self.path_var.set(path)
        self._clear_tree()
        self.engine.start(path)
        self.root.after(200, self._poll)

    def _poll(self) -> None:
        state, message, error, _analysis = self.engine.snapshot()
        if state == "running":
            self.status_var.set(message)
            self.root.after(200, self._poll)
            return
        if state == "error":
            self.status_var.set(error or "分析失败")
            messagebox.showerror("分析失败", error or "分析失败")
            return
        if state == "ready":
            _state, _message, _error, analysis = self.engine.snapshot()
            if analysis is None:
                return
            self.summary = {
                "mode": analysis.mode,
                "root": analysis.root,
                "line_count": analysis.line_count,
                "file_count": len(analysis.files),
                "start": analysis.start,
                "end": analysis.end,
                "elapsed": round(analysis.elapsed, 2),
                "counts": analysis.counts,
                "stats": analysis.stats,
                "levels": analysis.levels,
                "brief": analysis.brief,
                "files": analysis.files,
                "event_count": len(analysis.events),
                "issue_count": len(analysis.issues),
            }
            self._render_summary()
            self.reload(reset=True)

    def _render_summary(self) -> None:
        summary = self.summary or {}
        mode = "单文件" if summary.get("mode") == "file" else "目录"
        shown = summary.get("root", "")
        files = summary.get("files") or []
        if summary.get("mode") == "file" and files:
            shown = files[0]["path"]
        self.path_var.set(f"{mode}  {shown}  {summary.get('start') or '—'} 至 {summary.get('end') or '—'}")
        self.status_var.set(f"{summary.get('file_count', 0)} 个文件 · {summary.get('line_count', 0):,} 行 · {summary.get('elapsed', 0)} 秒")
        for child in self.cards.winfo_children():
            child.destroy()
        stats = summary.get("stats") or {}
        levels = summary.get("levels") or {}
        cards = [
            ("power", "电源控制", summary.get("counts", {}).get("power", 0)),
            ("led", "定位灯", stats.get("led_off", 0) + stats.get("led_flash", 0) + stats.get("led_other", 0)),
            ("emu", "编码卡", stats.get("emu", 0)),
            ("alert", "告警触发", stats.get("alert_raise", 0)),
            ("alert", "告警清除", stats.get("alert_clear", 0)),
            ("issue", "警告", levels.get("W", 0)),
            ("issue", "错误", levels.get("E", 0)),
        ]
        for cat, label, value in cards:
            self._button(self.cards, f"{value:,}  {label}", lambda c=cat: self.set_cat(c)).pack(side="left", padx=4)
        for child in self.pills.winfo_children():
            child.destroy()
        for cat, label in PILLS:
            button = self._button(self.pills, f"{label} {count_for(cat, summary):,}", lambda c=cat: self.set_cat(c))
            if cat == self.cat:
                button.configure(bg="#d9f2e4", fg=TEXT, highlightbackground=GREEN)
            button.pack(side="left", padx=3, pady=2)
        names = ["全部文件"] + [item["name"] for item in summary.get("files") or []]
        current = self.file_var.get()
        self.file_box["values"] = names
        if current not in names:
            self.file_var.set("全部文件")
        self.brief.configure(state="normal")
        self.brief.delete("1.0", "end")
        self.brief.insert("1.0", "\n".join(summary.get("brief") or []))
        self.brief.configure(state="disabled")

    def set_cat(self, cat: str) -> None:
        self.cat = cat
        self.group = cat in ("alert", "issue")
        self.offset = 0
        if self.summary:
            self._render_summary()
        self.reload(reset=False)

    def toggle_detail(self) -> None:
        self.group = not self.group
        self.offset = 0
        self.reload(reset=False)

    def _on_search(self, *_args) -> None:
        if self._search_job:
            self.root.after_cancel(self._search_job)
        self._search_job = self.root.after(250, lambda: self.reload(reset=True))

    def prev_page(self) -> None:
        if self.offset <= 0 or self.group:
            return
        self.offset = max(0, self.offset - self.limit)
        self.reload(reset=False)

    def next_page(self) -> None:
        if self.group or self.offset + self.limit >= self.total:
            return
        self.offset += self.limit
        self.reload(reset=False)

    def reload(self, reset: bool) -> None:
        if reset:
            self.offset = 0
        _state, _message, _error, analysis = self.engine.snapshot()
        if analysis is None:
            return
        if self.cat in ("alert", "issue"):
            self.detail_btn.configure(text="展开明细" if self.group else "回到汇总")
            if not self.detail_btn.winfo_ismapped():
                self.detail_btn.pack(side="left", padx=4, before=self.file_box)
        elif self.detail_btn.winfo_ismapped():
            self.detail_btn.pack_forget()
        if self.group and self.cat == "alert":
            rows = self._filter_groups(analysis.alert_groups)
            self.total = len(rows)
            self.pager_var.set(f"{len(rows):,} 组")
            self._show_rows(
                ("对象", "告警号", "触发", "清除", "最近值", "最近动作", "时间", "位置"),
                [
                    (row["target"], row["alert_id"], f"{row['raise']:,}", f"{row['clear']:,}",
                     row.get("last_val") or "", row.get("last_action") or "", row.get("ts") or "",
                     f"{row['file']}:{row['line']}")
                    for row in rows
                ],
                rows,
            )
            return
        if self.group and self.cat == "issue":
            rows = self._filter_groups(analysis.issue_groups[:80])
            self.total = len(rows)
            self.pager_var.set(f"{len(rows):,} 种")
            self._show_rows(
                ("级", "次数", "函数", "代表原文", "首次时间", "位置"),
                [
                    (row["level"], f"{row['count']:,}", row["func"], row.get("sample") or row.get("title") or "",
                     row.get("ts") or "", f"{row['file']}:{row['line']}")
                    for row in rows
                ],
                rows,
            )
            return
        file_name = "" if self.file_var.get() in ("", "全部文件") else self.file_var.get()
        order = "desc" if self.order_var.get() == "从晚到早" else "asc"
        data = query_rows(analysis, self.cat, self.query_var.get().strip(), file_name, order, self.offset, self.limit)
        self.total = data["total"]
        if data["total"]:
            page = data["offset"] // data["limit"] + 1
            pages = max(1, (data["total"] + data["limit"] - 1) // data["limit"])
            self.pager_var.set(f"{data['offset'] + 1:,}–{data['offset'] + len(data['rows']):,} / {data['total']:,} · {page}/{pages}")
        else:
            self.pager_var.set("0 条")
        self._show_rows(
            ("时间", "级", "操作", "对象", "结果", "位置"),
            [
                (row["ts"], row["level"], f"{row['title']}    {row.get('func') or ''}", row.get("target") or "",
                 row.get("result") or "", f"{row['file']}:{row['line']}")
                for row in data["rows"]
            ],
            data["rows"],
        )
        if not data["rows"] and self.summary and not self.summary.get("event_count"):
            self.status_var.set("没有抽出控制、告警或状态变化。周期日志写在分析说明里。")

    def _filter_groups(self, rows: list[dict]) -> list[dict]:
        needle = self.query_var.get().strip().lower()
        file_name = "" if self.file_var.get() in ("", "全部文件") else self.file_var.get()
        picked = []
        for row in rows:
            if file_name and row.get("file") != file_name:
                continue
            if needle and needle not in " ".join(str(value) for value in row.values()).lower():
                continue
            picked.append(row)
        return picked

    def _clear_tree(self) -> None:
        if self.tree is not None:
            self.tree.destroy()
            self.tree = None
        self.row_by_iid.clear()

    def _show_rows(self, columns: tuple[str, ...], values: list[tuple], rows: list[dict]) -> None:
        self._clear_tree()
        tree = ttk.Treeview(self.table_frame, columns=columns, show="headings", selectmode="browse")
        for name in columns:
            width = 360 if name in ("操作", "代表原文") else 160 if name in ("时间", "位置", "对象") else 80
            tree.heading(name, text=name)
            tree.column(name, width=width, minwidth=60, stretch=name in ("操作", "代表原文", "对象"))
        tree.tag_configure("E", foreground=RED)
        tree.tag_configure("W", foreground=AMBER)
        tree.tag_configure("I", foreground=BLUE)
        tree.tag_configure("D", foreground=MUTED)
        ybar = ttk.Scrollbar(self.table_frame, orient="vertical", command=tree.yview)
        xbar = ttk.Scrollbar(self.table_frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        tree.grid(row=0, column=0, sticky="nsew")
        ybar.grid(row=0, column=1, sticky="ns")
        xbar.grid(row=1, column=0, sticky="ew")
        self.table_frame.rowconfigure(0, weight=1)
        self.table_frame.columnconfigure(0, weight=1)
        self.tree = tree
        for index, (row, value) in enumerate(zip(rows, values)):
            iid = str(index)
            level = str(row.get("level") or "")
            tree.insert("", "end", iid=iid, values=value, tags=(level,) if level in "EWDI" else ())
            self.row_by_iid[iid] = row
        tree.bind("<<TreeviewSelect>>", self._on_select)

    def _on_select(self, _event=None) -> None:
        if self.tree is None:
            return
        selected = self.tree.selection()
        if not selected:
            return
        row = self.row_by_iid.get(selected[0])
        if row:
            self.show_log(row["path"], int(row["line"]), row.get("file") or "")

    def show_log(self, path: str, line: int, file_name: str) -> None:
        _state, _message, _error, analysis = self.engine.snapshot()
        if analysis is None:
            return
        try:
            data = read_context(analysis, path, line, max(1, line - 80), line + 120)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("无法打开日志", str(exc))
            return
        self.log_state = {
            "path": data["path"], "file": data["file"] or file_name, "line": line,
            "start": data["start"], "end": data["end"], "total": data["total"],
        }
        self._paint_log(data)

    def extend_log(self, delta_start: int, delta_end: int) -> None:
        if not self.log_state:
            return
        _state, _message, _error, analysis = self.engine.snapshot()
        if analysis is None:
            return
        try:
            data = read_context(
                analysis, self.log_state["path"], self.log_state["line"],
                max(1, self.log_state["start"] + delta_start), self.log_state["end"] + delta_end,
            )
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("无法打开日志", str(exc))
            return
        self.log_state["start"] = data["start"]
        self.log_state["end"] = data["end"]
        self.log_state["total"] = data["total"]
        self._paint_log(data)

    def jump_hit(self) -> None:
        if self.log_state:
            self.show_log(self.log_state["path"], self.log_state["line"], self.log_state["file"])

    def system_open(self) -> None:
        if not self.log_state:
            return
        try:
            open_external(self.log_state["path"])
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("无法打开", str(exc))

    def open_folder(self) -> None:
        if not self.log_state:
            return
        try:
            open_containing_folder(self.log_state["path"])
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("无法打开目录", str(exc))

    def _paint_log(self, data: dict) -> None:
        self.log_title.set(f"{data['file']}:{self.log_state['line']}")
        self.log_path_var.set(data["path"])
        self._set_log_buttons(True)
        self.earlier_btn.configure(state="disabled" if data["start"] <= 1 else "normal")
        self.later_btn.configure(state="disabled" if data["end"] >= data["total"] else "normal")
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        hit_line = None
        for row in data["rows"]:
            line_start = self.log.index("end-1c")
            self.log.insert("end", f"{row['n']:>7}  ", "muted")
            self.log.insert("end", row["text"] + "\n")
            if row["n"] == self.log_state["line"]:
                hit_line = line_start.split(".")[0]
                self.log.tag_add("hit", f"{hit_line}.0", f"{hit_line}.end")
        self.log.configure(state="disabled")
        if hit_line:
            self.log.see(f"{hit_line}.0")

    def _set_log_buttons(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for button in (self.earlier_btn, self.later_btn, self.jump_btn, self.folder_btn, self.open_btn):
            button.configure(state=state)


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
