"""分析窗口：上面筛选，左边操作表，右边日志原文。"""

from __future__ import annotations

import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from device_fetch import (
    DEFAULT_PASSWORD,
    DEFAULT_USER,
    fetch_logs,
    push_image,
    read_chassis_version,
    start_upgrade,
)
from ops_analyze import KEY_CATS, STATE_CATS, Analysis, analyze, query_rows
from win_shell import choose_dropped, install_windows_drop, open_containing_folder, open_external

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
    ("fru_read", "FRU读取"),
    ("as", "主备"),
    ("link", "链路"),
    ("process", "进程"),
    ("psu", "电源模块"),
    ("threshold", "阈值"),
    ("state", "状态变化"),
    ("alert", "告警"),
    ("issue", "异常"),
]

def asset_path(name: str) -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS")) / "assets" / name
    return Path(__file__).resolve().parent / "assets" / name


def _action_text(title: str, target: str) -> str:
    """操作列只留动作。槽位已经在对象列，不再重复。"""
    text = title.strip()
    slot = target.strip()
    if slot and slot in text:
        text = text.replace(slot, "", 1)
        text = text.replace("：，", "：").replace("： ", "：")
        text = " ".join(text.split()).strip(" ：:，,")
    return text or title


def count_for(cat: str, summary: dict) -> int:
    counts = summary.get("counts") or {}
    if cat == "key":
        return sum(counts.get(name, 0) for name in KEY_CATS)
    if cat == "state":
        return sum(counts.get(name, 0) for name in STATE_CATS)
    if cat == "issue":
        return summary.get("issue_count") or 0
    if cat == "alert":
        return summary.get("alert_group_count") or 0
    if cat == "fru_read":
        return summary.get("fru_read_group_count") or 0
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
    more_after = False
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for number, text in enumerate(handle, 1):
            if number < start:
                continue
            if number > end:
                more_after = True
                total = max(total, number)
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
        "more_before": start > 1,
        "more_after": more_after or (total > 0 and (rows[-1]["n"] if rows else start) < total),
        "rows": rows,
    }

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
        self._device_lock = threading.Lock()
        self._device_state = "idle"
        self._device_message = ""
        self._device_error = ""
        self._device_dest = ""
        self._device_version = ""
        self._device_kind = ""
        self._device_host = ""
        self._linked_host = ""
        self.tree: ttk.Treeview | None = None
        self.ui_font = ("Microsoft YaHei UI", 10) if sys.platform == "win32" else ("TkDefaultFont", 10)
        self.mono = ("Consolas", 10) if sys.platform == "win32" else ("TkFixedFont", 10)

        root.title(f"CHMC 日志操作分析 {VERSION}")
        self._set_window_icon()
        root.geometry("1440x820")
        root.minsize(1100, 640)
        root.configure(bg=BG)
        root.option_add("*Font", self.ui_font)
        self._style()
        self._build()
        if auto and log_path is not None and log_path.exists():
            self.analyze(str(log_path))
        else:
            self._set_status("选择目录或文件，也可以把目录拖到窗口")
            self.path_var.set("")
        install_windows_drop(root, self.accept_dropped)

    def _set_window_icon(self) -> None:
        ico = asset_path("chassis.ico")
        if sys.platform == "win32" and ico.is_file():
            try:
                self.root.iconbitmap(default=str(ico))
                return
            except tk.TclError:
                pass
        png = asset_path("chassis.png")
        if not png.is_file():
            return
        try:
            self._icon_image = tk.PhotoImage(file=str(png))
            self.root.iconphoto(True, self._icon_image)
        except tk.TclError:
            return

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
        self.root.rowconfigure(4, weight=1)

        header = tk.Frame(self.root, bg=PANEL, padx=12, pady=10, highlightthickness=1, highlightbackground=LINE)
        header.grid(row=0, column=0, sticky="ew")
        tk.Label(header, text="CHMC 日志操作分析", bg=PANEL, fg=TEXT, font=(self.ui_font[0], 13, "bold")).pack(side="left")
        self.path_var = tk.StringVar()
        tk.Label(header, textvariable=self.path_var, bg=PANEL, fg=MUTED, anchor="w").pack(side="left", fill="x", expand=True, padx=12)
        self.status_var = tk.StringVar(value="")
        self.status_label = tk.Label(header, textvariable=self.status_var, bg=PANEL, fg=MUTED, font=self.ui_font)
        self.status_label.pack(side="left", padx=8)
        self._button(header, "选择目录", self.pick_dir).pack(side="left", padx=4)
        self._button(header, "选择文件", self.pick_file).pack(side="left")

        device = tk.Frame(self.root, bg=PANEL, padx=12, pady=8, highlightthickness=1, highlightbackground=LINE)
        device.grid(row=1, column=0, sticky="ew")
        controls = tk.Frame(device, bg=PANEL)
        controls.pack(fill="x")
        tk.Label(controls, text="设备 IP", bg=PANEL, fg=TEXT).pack(side="left")
        self.host_var = tk.StringVar()
        tk.Entry(
            controls, textvariable=self.host_var, bg=PANEL, fg=TEXT, insertbackground=TEXT,
            relief="flat", width=16, highlightthickness=1, highlightbackground=LINE, highlightcolor=GREEN,
        ).pack(side="left", padx=(6, 10), ipady=4)
        tk.Label(controls, text="用户", bg=PANEL, fg=TEXT).pack(side="left")
        self.user_var = tk.StringVar(value=DEFAULT_USER)
        tk.Entry(
            controls, textvariable=self.user_var, bg=PANEL, fg=TEXT, insertbackground=TEXT,
            relief="flat", width=10, highlightthickness=1, highlightbackground=LINE, highlightcolor=GREEN,
        ).pack(side="left", padx=(6, 10), ipady=4)
        tk.Label(controls, text="密码", bg=PANEL, fg=TEXT).pack(side="left")
        self.password_var = tk.StringVar(value=DEFAULT_PASSWORD)
        tk.Entry(
            controls, textvariable=self.password_var, bg=PANEL, fg=TEXT, insertbackground=TEXT,
            relief="flat", width=12, highlightthickness=1, highlightbackground=LINE, highlightcolor=GREEN,
        ).pack(side="left", padx=(6, 10), ipady=4)
        self.connect_btn = self._button(controls, "接设备", self.connect_device)
        self.fetch_btn = self._button(controls, "获取日志", self.fetch_device_logs)
        self.disconnect_btn = self._button(controls, "断开连接", self.disconnect_device)
        for button in (self.connect_btn, self.fetch_btn, self.disconnect_btn):
            button.configure(bg="#d5dbe2", activebackground="#c5ced6")
            button.pack(side="left", padx=(0, 4))
        self.disconnect_btn.configure(state="disabled")
        self.link_var = tk.StringVar(value="")
        self.link_label = tk.Label(
            device, textvariable=self.link_var, bg=PANEL, fg=GREEN, anchor="w",
            font=(self.ui_font[0], self.ui_font[1], "bold"),
        )
        tk.Label(controls, text="升级包", bg=PANEL, fg=TEXT).pack(side="left", padx=(12, 0))
        self.image_var = tk.StringVar()
        tk.Entry(
            controls, textvariable=self.image_var, bg=PANEL, fg=TEXT, insertbackground=TEXT,
            relief="flat", width=28, highlightthickness=1, highlightbackground=LINE, highlightcolor=GREEN,
        ).pack(side="left", padx=(6, 4), ipady=4)
        self.pick_image_btn = self._button(controls, "选择", self.pick_image)
        self.push_btn = self._button(controls, "推送", self.push_device_image)
        self.upgrade_btn = self._button(controls, "升级", self.upgrade_device)
        for button in (self.pick_image_btn, self.push_btn, self.upgrade_btn):
            button.configure(bg="#d5dbe2", activebackground="#c5ced6")
            button.pack(side="left", padx=(0, 4))

        self.cards = tk.Frame(self.root, bg=BG, padx=12, pady=8)
        self.cards.grid(row=2, column=0, sticky="ew")
        self.pills = tk.Frame(self.root, bg=BG, padx=12, pady=4)
        self.pills.grid(row=3, column=0, sticky="ew")

        body = tk.PanedWindow(self.root, orient=tk.HORIZONTAL, bg=LINE, sashwidth=6, sashrelief="flat")
        body.grid(row=4, column=0, sticky="nsew")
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
        self.earlier_btn = self._button(log_head, "更早", lambda: self.extend_log(-200, 0))
        self.later_btn = self._button(log_head, "更晚", lambda: self.extend_log(0, 200))
        self.jump_btn = self._button(log_head, "定位", self.jump_hit)
        self.open_btn = self._button(log_head, "系统打开", self.system_open)
        self.open_btn.configure(bg="#d5dbe2", activebackground="#c5ced6")
        self.folder_btn = self._button(log_head, "打开目录", self.open_folder)
        self.folder_btn.configure(bg="#d5dbe2", activebackground="#c5ced6")
        for button in (self.open_btn, self.folder_btn, self.jump_btn, self.later_btn, self.earlier_btn):
            button.pack(side="right", padx=3)
        titles = tk.Frame(log_head, bg=PANEL)
        titles.pack(side="left", fill="x", expand=True)
        self.log_title = tk.StringVar(value="日志原文")
        self.log_path_var = tk.StringVar(value="点击左侧一条分析结果，打开对应日志并定位到那一行。")
        tk.Label(titles, textvariable=self.log_title, bg=PANEL, fg=TEXT, anchor="w", font=(self.ui_font[0], 11, "bold")).pack(fill="x")
        tk.Label(titles, textvariable=self.log_path_var, bg=PANEL, fg=MUTED, anchor="w").pack(fill="x")
        self._set_log_buttons(False)

        find_bar = tk.Frame(right, bg=PANEL, padx=8, pady=6)
        find_bar.pack(fill="x")
        tk.Label(find_bar, text="关键字", bg=PANEL, fg=TEXT).pack(side="left")
        self.log_find_var = tk.StringVar()
        self._log_find_job: str | None = None
        self.log_find_var.trace_add("write", self._on_log_find)
        tk.Entry(
            find_bar, textvariable=self.log_find_var, bg=PANEL, fg=TEXT, insertbackground=TEXT,
            relief="flat", highlightthickness=1, highlightbackground=LINE, highlightcolor=GREEN,
        ).pack(side="left", fill="x", expand=True, padx=(6, 0), ipady=3)

        log_wrap = tk.Frame(right, bg=PANEL)
        log_wrap.pack(fill="both", expand=True)
        self.log = tk.Text(
            log_wrap, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
            wrap="none", font=self.mono, padx=8, pady=6, insertwidth=0, cursor="xterm",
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
        self.log.tag_configure("mark", background="#ff9d3c", foreground=TEXT)
        self.log.tag_configure("muted", foreground="#4e5d6e")
        self.log.tag_raise("mark")
        self._selectable(self.log)

        brief = tk.Frame(self.root, bg=BG, padx=12)
        brief.grid(row=5, column=0, sticky="ew")
        self._button(brief, "分析说明", self.toggle_brief).pack(side="left", pady=6)
        self.brief = tk.Text(brief, height=7, bg=PANEL, fg=TEXT, relief="flat", wrap="word", font=self.ui_font)
        self.brief.configure(state="disabled")

    def _selectable(self, widget: tk.Text) -> None:
        """允许鼠标选中和复制，不让键盘改掉日志内容。"""
        menu = tk.Menu(widget, tearoff=0)
        menu.add_command(label="复制", command=lambda: self._copy_text(widget))
        menu.add_command(label="全选", command=lambda: widget.tag_add("sel", "1.0", "end-1c"))

        def block_edit(event: tk.Event) -> str | None:
            if event.state & 0x4 and event.keysym.lower() in {"c", "a", "insert"}:
                return None
            if event.keysym in {
                "Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next",
                "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
                "KP_Left", "KP_Right", "KP_Up", "KP_Down", "KP_Home", "KP_End",
                "KP_Prior", "KP_Next",
            }:
                return None
            return "break"

        def popup(event: tk.Event) -> str:
            widget.focus_set()
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()
            return "break"

        widget.bind("<Key>", block_edit)
        widget.bind("<<Paste>>", lambda _event: "break")
        widget.bind("<<Cut>>", lambda _event: "break")
        widget.bind("<Button-3>", popup)

    def _copy_text(self, widget: tk.Text) -> None:
        try:
            text = widget.get("sel.first", "sel.last")
        except tk.TclError:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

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

    def _device_login(self) -> tuple[str, str, str]:
        return self.host_var.get().strip(), self.user_var.get().strip() or DEFAULT_USER, self.password_var.get()

    def _set_status(self, message: str) -> None:
        self.status_var.set(message)
        self.status_label.configure(fg=MUTED, font=self.ui_font)

    def _set_link(self, host: str, version: str) -> None:
        self._linked_host = host
        if host:
            shown = f"已连接 {host}，机框版本 {version}" if version else f"已连接 {host}"
            self.link_var.set(shown)
            if not self.link_label.winfo_ismapped():
                self.link_label.pack(fill="x", pady=(6, 0))
            self.disconnect_btn.configure(state="normal")
        else:
            self.link_var.set("")
            if self.link_label.winfo_ismapped():
                self.link_label.pack_forget()
            self.disconnect_btn.configure(state="disabled")

    def _set_device_busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        for button in (self.connect_btn, self.fetch_btn, self.pick_image_btn, self.push_btn, self.upgrade_btn):
            button.configure(state=state)
        if busy or not self._linked_host:
            self.disconnect_btn.configure(state="disabled")
        else:
            self.disconnect_btn.configure(state="normal")

    def disconnect_device(self) -> None:
        with self._device_lock:
            if self._device_state == "running":
                return
        self._set_link("", "")
        self._set_status("已断开连接")

    def connect_device(self) -> None:
        host, user, password = self._device_login()
        if not host:
            messagebox.showwarning("接设备", "请填写设备 IP")
            return
        self._start_device("connect", host, user, password, f"正在连接 {host}…")

    def fetch_device_logs(self) -> None:
        host, user, password = self._device_login()
        if not host:
            messagebox.showwarning("获取日志", "请填写设备 IP")
            return
        self._start_device("fetch", host, user, password, f"正在连接 {host}，准备获取日志…")

    def _start_device(self, kind: str, host: str, user: str, password: str, message: str, image: str = "") -> None:
        with self._device_lock:
            if self._device_state == "running":
                return
            self._device_state = "running"
            self._device_message = message
            self._device_error = ""
            self._device_dest = ""
            self._device_version = ""
            self._device_kind = kind
            self._device_host = host
        self._set_device_busy(True)
        self._set_status(message)
        threading.Thread(target=self._device_worker, args=(kind, host, user, password, image), daemon=True).start()
        self.root.after(200, self._poll_device)

    def _device_worker(self, kind: str, host: str, user: str, password: str, image: str) -> None:
        try:
            def progress(text: str) -> None:
                with self._device_lock:
                    self._device_message = text

            dest = ""
            version = ""
            if kind == "connect":
                version = read_chassis_version(host, user, password)
                text = f"已连接 {host}，机框版本 {version}"
            elif kind == "fetch":
                folder, count = fetch_logs(host, user, password, progress)
                dest = str(folder)
                text = f"已获取 {count} 个文件到 {folder}"
            elif kind == "push":
                remote = push_image(host, user, password, image, progress)
                text = f"已推送到 {remote}"
            else:
                command = start_upgrade(host, user, password, image)
                text = f"已下发升级：{command}"
            with self._device_lock:
                self._device_state = "ready"
                self._device_message = text
                self._device_dest = dest
                self._device_version = version
                self._device_error = ""
        except Exception as exc:  # noqa: BLE001 - shown in the window
            failed = {"connect": "连接失败", "fetch": "获取日志失败", "push": "推送失败"}.get(kind, "升级失败")
            with self._device_lock:
                self._device_state = "error"
                self._device_error = str(exc)
                self._device_message = failed

    def _poll_device(self) -> None:
        with self._device_lock:
            state = self._device_state
            message = self._device_message
            error = self._device_error
            dest = self._device_dest
            version = self._device_version
        if state == "running":
            self._set_status(message)
            self.root.after(200, self._poll_device)
            return
        self._set_device_busy(False)
        if state == "error":
            self._set_status(error or message)
            messagebox.showerror("设备", error or message)
            with self._device_lock:
                self._device_state = "idle"
            return
        if state == "ready":
            with self._device_lock:
                self._device_state = "idle"
                self._device_dest = ""
                kind = self._device_kind
                host = self._device_host
            if kind == "connect":
                self._set_link(host, version)
                self._set_status("")
            else:
                self._set_status(message)
            if dest:
                self.analyze(dest)

    def pick_image(self) -> None:
        chosen = filedialog.askopenfilename(
            title="选择升级包",
            initialdir=self.initial_dir(),
            filetypes=[("升级包", "*.img"), ("全部文件", "*.*")],
        )
        if chosen:
            self.image_var.set(chosen)

    def push_device_image(self) -> None:
        host, user, password = self._device_login()
        if not host:
            messagebox.showwarning("推送", "请填写设备 IP")
            return
        if not self.image_var.get().strip():
            messagebox.showwarning("推送", "请选择升级包")
            return
        name = Path(self.image_var.get().strip()).name
        self._start_device("push", host, user, password, f"正在把 {name} 推送到 /root …", self.image_var.get().strip())

    def upgrade_device(self) -> None:
        host, user, password = self._device_login()
        image = self.image_var.get().strip()
        if not host:
            messagebox.showwarning("升级", "请填写设备 IP")
            return
        if not image:
            messagebox.showwarning("升级", "请选择升级包")
            return
        name = Path(image).name
        if not messagebox.askyesno("升级", f"将在 {host} 上用 /root/{name} 执行 updateEngine 并重启。继续？"):
            return
        self._start_device("upgrade", host, user, password, f"正在下发升级 {name} …", image)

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
        self._set_status("正在分析…")
        self.path_var.set(path)
        self._clear_tree()
        self.engine.start(path)
        self.root.after(200, self._poll)

    def _poll(self) -> None:
        state, message, error, _analysis = self.engine.snapshot()
        if state == "running":
            self._set_status(message)
            self.root.after(200, self._poll)
            return
        if state == "error":
            self._set_status(error or "分析失败")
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
                "alert_group_count": len(analysis.alert_groups),
                "fru_read_group_count": len(analysis.fru_read_groups),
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
        self._set_status(f"{summary.get('file_count', 0)} 个文件 · {summary.get('line_count', 0):,} 行 · {summary.get('elapsed', 0)} 秒")
        for child in self.cards.winfo_children():
            child.destroy()
        stats = summary.get("stats") or {}
        levels = summary.get("levels") or {}
        cards = [
            ("power", "电源控制", summary.get("counts", {}).get("power", 0)),
            ("led", "定位灯", stats.get("led_off", 0) + stats.get("led_flash", 0) + stats.get("led_other", 0)),
            ("emu", "编码卡", stats.get("emu", 0)),
            ("fru_read", "FRU读取", summary.get("fru_read_group_count") or 0),
            ("alert", "告警", summary.get("alert_group_count") or 0),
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
        self.group = cat in ("alert", "issue", "fru_read")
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
        if self.cat in ("alert", "issue", "fru_read"):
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
        if self.group and self.cat == "fru_read":
            rows = self._filter_groups(analysis.fru_read_groups)
            self.total = len(rows)
            self.pager_var.set(f"{len(rows):,} 组")
            self._show_rows(
                ("槽位", "失败", "读成", "最近结果", "时间", "位置"),
                [
                    (row["target"], f"{row['fail']:,}", f"{row['ok']:,}",
                     row.get("reason") or row.get("last_action") or "",
                     row.get("ts") or "", f"{row['file']}:{row['line']}")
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
                (row["ts"], row["level"], _action_text(row.get("title") or "", row.get("target") or ""), row.get("target") or "",
                 row.get("result") or "", f"{row['file']}:{row['line']}")
                for row in data["rows"]
            ],
            data["rows"],
        )
        if not data["rows"] and self.summary and not self.summary.get("event_count"):
            self._set_status("没有抽出控制、告警或状态变化。周期日志写在分析说明里。")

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
        self._paint_log(data, focus="hit")

    def extend_log(self, delta_start: int, delta_end: int) -> None:
        if not self.log_state:
            return
        _state, _message, _error, analysis = self.engine.snapshot()
        if analysis is None:
            return
        new_start = self.log_state["start"] + delta_start
        new_end = self.log_state["end"] + delta_end
        if new_start < 1:
            new_start = 1
        if new_end - new_start > 2000:
            if delta_start < 0:
                new_end = new_start + 2000
            else:
                new_start = max(1, new_end - 2000)
        try:
            data = read_context(
                analysis, self.log_state["path"], self.log_state["line"], new_start, new_end,
            )
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("无法打开日志", str(exc))
            return
        self.log_state["start"] = data["start"]
        self.log_state["end"] = data["end"]
        self.log_state["total"] = data["total"]
        self._paint_log(data, focus="start" if delta_start < 0 else "end")

    def jump_hit(self) -> None:
        if not self.log_state:
            return
        if self.log.tag_ranges("hit"):
            self._reveal("hit")
            return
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

    def _paint_log(self, data: dict, focus: str = "hit") -> None:
        self.log_title.set(f"{data['file']}:{self.log_state['line']}")
        self.log_path_var.set(f"显示 {data['start']}–{data['end']} 行 / 共 {data['total']} 行    {data['path']}")
        self._set_log_buttons(True)
        self.earlier_btn.configure(state="normal" if data.get("more_before") else "disabled")
        self.later_btn.configure(state="normal" if data.get("more_after") else "disabled")
        self.log.delete("1.0", "end")
        hit_line = None
        for row in data["rows"]:
            line_start = self.log.index("end-1c")
            self.log.insert("end", f"{row['n']:>7}  ", "muted")
            self.log.insert("end", row["text"] + "\n")
            if row["n"] == self.log_state["line"]:
                hit_line = line_start.split(".")[0]
                self.log.tag_add("hit", f"{hit_line}.0", f"{hit_line}.end")
        self._highlight_log()
        self._reveal(focus if focus != "hit" or hit_line else "start")

    def _on_log_find(self, *_args) -> None:
        if self._log_find_job:
            self.root.after_cancel(self._log_find_job)
        self._log_find_job = self.root.after(120, self._highlight_log)

    def _highlight_log(self) -> None:
        self._log_find_job = None
        self.log.tag_remove("mark", "1.0", "end")
        needle = self.log_find_var.get().strip()
        if not needle:
            return
        start = "1.0"
        while True:
            pos = self.log.search(needle, start, stopindex="end", nocase=True)
            if not pos:
                break
            end = f"{pos}+{len(needle)}c"
            self.log.tag_add("mark", pos, end)
            start = end

    def _reveal(self, focus: str) -> None:
        if focus == "end":
            self.log.see("end-1c")
            return
        if focus == "start":
            self.log.see("1.0")
            return
        ranges = self.log.tag_ranges("hit")
        if ranges:
            self.log.see(ranges[0])

    def _set_log_buttons(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for button in (self.earlier_btn, self.later_btn, self.jump_btn, self.folder_btn, self.open_btn):
            button.configure(state=state)
