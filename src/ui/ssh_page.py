"""SSH 终端页：用设备栏里的地址登录，并保持一个可输入的 shell。"""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox, ttk

from device.fetch import ShellSession, shell_pieces
from ui.theme import BG, LINE, MUTED, PANEL


def shell_key(keysym: str, char: str) -> str | None:
    """把键盘按键转成发给 shell 的内容。复制和全选返回 None。"""
    arrows = {
        "Return": "\r",
        "KP_Enter": "\r",
        "BackSpace": "\x7f",
        "Tab": "\t",
        "Up": "\x1b[A",
        "Down": "\x1b[B",
        "Right": "\x1b[C",
        "Left": "\x1b[D",
        "KP_Up": "\x1b[A",
        "KP_Down": "\x1b[B",
        "KP_Right": "\x1b[C",
        "KP_Left": "\x1b[D",
        "Home": "\x1b[H",
        "End": "\x1b[F",
        "Delete": "\x1b[3~",
        "Prior": "\x1b[5~",
        "Next": "\x1b[6~",
    }
    if keysym in arrows:
        return arrows[keysym]
    if char and (char.isprintable() or char == "\t"):
        return char
    return None


class SshPage:
    def __init__(self, app, notebook: ttk.Notebook) -> None:
        self.app = app
        self.frame = tk.Frame(notebook, bg=BG)
        notebook.add(self.frame, text="SSH终端", image=app.kit.icon("link"), compound="left")
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(1, weight=1)
        self.session: ShellSession | None = None
        self._lock = threading.Lock()
        self._opening = False
        self._want_close = False
        self._error = ""
        self._opened = False
        self._cancel_pending = False
        self._after: str | None = None
        self._build()
        app.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build(self) -> None:
        bar = tk.Frame(self.frame, bg=PANEL, padx=12, pady=8, highlightthickness=1, highlightbackground="#7aa2c8")
        bar.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 4))
        self.connect_btn = self.app.kit.button(bar, "登录", self.connect, "link", "green")
        self.disconnect_btn = self.app.kit.button(bar, "断开", self.disconnect, "unlink", "red")
        self.interrupt_btn = self.app.kit.button(bar, "中断", self.interrupt, "unlink")
        for button in (self.connect_btn, self.disconnect_btn, self.interrupt_btn):
            button.pack(side="left", padx=(0, 4))
        self.disconnect_btn.configure(state="disabled")
        self.interrupt_btn.configure(state="disabled")
        self.state_var = tk.StringVar(value="使用上方的设备 IP、用户和密码登录。登录后直接在下面输入命令。")
        tk.Label(bar, textvariable=self.state_var, bg=PANEL, fg=MUTED, anchor="w").pack(side="left", fill="x", expand=True, padx=8)

        term = tk.Frame(self.frame, bg="#1b2430", highlightthickness=1, highlightbackground=LINE)
        term.grid(row=1, column=0, sticky="nsew", padx=12, pady=(4, 8))
        term.rowconfigure(0, weight=1)
        term.columnconfigure(0, weight=1)
        self.view = tk.Text(
            term, bg="#1b2430", fg="#e7eef5", insertbackground="#e7eef5", relief="flat",
            wrap="char", font=self.app.mono, padx=8, pady=8, insertwidth=2, cursor="xterm",
        )
        ybar = ttk.Scrollbar(term, orient="vertical", command=self.view.yview)
        self.view.configure(yscrollcommand=ybar.set)
        self.view.grid(row=0, column=0, sticky="nsew")
        ybar.grid(row=0, column=1, sticky="ns")
        self.view.bind("<Key>", self._on_key)
        self.view.bind("<<Paste>>", self._paste_event)
        menu = tk.Menu(self.view, tearoff=0)
        menu.add_command(label="复制", command=lambda: self.app.kit.copy_text(self.view))
        menu.add_command(label="粘贴", command=self._paste)
        menu.add_command(label="全选", command=lambda: self.view.tag_add("sel", "1.0", "end-1c"))

        def popup(event: tk.Event) -> str:
            self.view.focus_set()
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()
            return "break"

        self.view.bind("<Button-3>", popup)

    def connect(self) -> None:
        host, user, password = self.app.login()
        if not host:
            messagebox.showwarning("SSH 登录", "请填写设备 IP")
            return
        with self._lock:
            if self._opening or self.session is not None:
                return
            self._opening = True
            self._want_close = False
            self._error = ""
            self._opened = False
        self._set_busy(True)
        self.state_var.set(f"正在登录 {host} …")
        self._write_raw(f"\n$ 正在登录 {host}\n")
        threading.Thread(target=self._open, args=(host, user, password), daemon=True).start()
        self._schedule()

    def _open(self, host: str, user: str, password: str) -> None:
        session = ShellSession()
        try:
            session.open(host, user, password)
        except Exception as exc:  # noqa: BLE001 - shown in the terminal
            with self._lock:
                self._opening = False
                if not self._want_close:
                    self._error = str(exc)
            return
        with self._lock:
            self._opening = False
            if self._want_close:
                session.close()
                return
            self.session = session
            self._opened = True
            self._host = host

    def disconnect(self) -> None:
        with self._lock:
            self._want_close = True
            session = self.session
            opening = self._opening
            self.session = None
            self._opened = False
            if opening:
                self._cancel_pending = True
        if session is not None:
            session.close()
        self._set_busy(False)
        if opening:
            self.connect_btn.configure(state="disabled")
            self.state_var.set("正在断开…")
            return
        self.state_var.set("已断开 SSH。")
        self._write_raw("\n$ 连接已断开\n")

    def interrupt(self) -> None:
        self._send("\x03")

    def _on_key(self, event: tk.Event) -> str:
        ctrl = bool(event.state & 0x4)
        key = event.keysym.lower()
        if ctrl and key == "c" and self.view.tag_ranges("sel"):
            self.app.kit.copy_text(self.view)
            return "break"
        if ctrl and key == "c":
            self._send("\x03")
            return "break"
        if (ctrl and key == "v") or (bool(event.state & 0x1) and event.keysym == "Insert"):
            self._paste()
            return "break"
        if ctrl and key == "a":
            self.view.tag_add("sel", "1.0", "end-1c")
            return "break"
        if ctrl and key == "insert":
            self.app.kit.copy_text(self.view)
            return "break"
        text = shell_key(event.keysym, event.char or "")
        if text:
            self._send(text)
        return "break"

    def _paste_event(self, _event: tk.Event) -> str:
        self._paste()
        return "break"

    def _paste(self) -> None:
        try:
            text = self.app.root.clipboard_get()
        except tk.TclError:
            return
        self._send(text.replace("\r\n", "\r").replace("\n", "\r"))

    def _send(self, text: str) -> None:
        with self._lock:
            session = self.session
        if session is None:
            return
        try:
            session.send(text)
        except Exception as exc:  # noqa: BLE001 - shown in the terminal
            self._write_raw(f"\n$ {exc}\n")

    def _schedule(self) -> None:
        if self._after is None:
            self._after = self.app.root.after(80, self._poll)

    def _poll(self) -> None:
        self._after = None
        with self._lock:
            session = self.session
            error = self._error
            opened = self._opened
            opening = self._opening
            cancel_pending = self._cancel_pending and not opening
            self._error = ""
            self._opened = False
            if cancel_pending:
                self._cancel_pending = False
        if error:
            self._set_busy(False)
            self.state_var.set("登录失败")
            self._write_raw(f"\n$ {error}\n")
            messagebox.showerror("SSH 登录", error)
        elif opened:
            self._set_busy(False, connected=True)
            self.state_var.set(f"已进入 {getattr(self, '_host', '')} 的 shell，直接输入命令")
            self.view.focus_set()
            self.view.mark_set("insert", "end")
        elif cancel_pending:
            self._set_busy(False)
            self.state_var.set("已断开 SSH。")
            self._write_raw("\n$ 连接已断开\n")
        if session is not None:
            for item in session.drain():
                if item is None:
                    self.disconnect()
                    return
                if isinstance(item, Exception):
                    self._write_raw(f"\n$ {item}\n")
                    self.disconnect()
                    return
                self._write_remote(item)
        if opening or session is not None:
            self._schedule()

    def _write_remote(self, text: str) -> None:
        for piece in shell_pieces(text):
            if piece in {"\n", "\r\n"}:
                self.view.insert("end", "\n")
            elif piece == "\r":
                self.view.delete("end-1c linestart", "end-1c")
            elif piece == "\b":
                if self.view.index("end-1c") != self.view.index("end-1c linestart"):
                    self.view.delete("end-2c", "end-1c")
            elif piece:
                self.view.insert("end", piece)
        self.view.mark_set("insert", "end")
        self.view.see("end")

    def _write_raw(self, text: str) -> None:
        self.view.insert("end", text)
        self.view.mark_set("insert", "end")
        self.view.see("end")

    def _set_busy(self, busy: bool, connected: bool = False) -> None:
        self.connect_btn.configure(state="disabled" if busy or connected else "normal")
        self.disconnect_btn.configure(state="normal" if busy or connected else "disabled")
        self.interrupt_btn.configure(state="normal" if connected else "disabled")

    def _on_close(self) -> None:
        with self._lock:
            self._want_close = True
            session = self.session
            self.session = None
        if session is not None:
            session.close()
        self.app.root.destroy()
