"""DMS 配置页：读取和修改 chmc.conf 里的 wss 地址。"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from ui.theme import BG, BLUE, GREEN, MUTED, PANEL, RED


class DmsPage:
    def __init__(self, app, notebook: ttk.Notebook) -> None:
        self.app = app
        self.frame = tk.Frame(notebook, bg=BG)
        notebook.add(self.frame, text="DMS配置", image=app.kit.icon("link"), compound="left")
        self.frame.columnconfigure(0, weight=1)
        self._build()

    def action_buttons(self) -> tuple[tk.Button, tk.Button]:
        return (self.dms_read_btn, self.dms_write_btn)

    def set_endpoint(self, ip: str, port: str, *, written: bool = False) -> None:
        self.dms_ip_var.set(ip)
        self.dms_port_var.set(port)
        if written:
            self._show_status(f"已下发 {ip} {port}，并重启 chmc", GREEN)
        else:
            self._show_status(f"已读取设备配置：{ip} {port}", GREEN)

    def show_pending(self, message: str) -> None:
        self._show_status(message, MUTED)

    def show_error(self, message: str) -> None:
        self._show_status(message, RED)

    def _show_status(self, message: str, color: str) -> None:
        self.dms_status_var.set(message)
        self.dms_status.configure(fg=color)

    def _build(self) -> None:
        card = tk.Frame(self.frame, bg=PANEL, padx=12, pady=10, highlightthickness=1, highlightbackground="#7aa2c8")
        card.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 4))
        tk.Label(
            card, text="DMS 配置", bg=PANEL, fg=BLUE, image=self.app.kit.icon("link"), compound="left",
            font=(self.app.ui_font[0], 11, "bold"),
        ).pack(anchor="w")
        tk.Label(
            card, text="读取和修改 /etc/ipmi/chmc.conf 里的 wss 地址。下发后执行 systemctl restart chmc。",
            bg=PANEL, fg=MUTED, anchor="w",
        ).pack(anchor="w", pady=(6, 0))
        self.dms_status_var = tk.StringVar(value="点击「读取」获取设备上的 DMS 配置")
        self.dms_status = tk.Label(card, textvariable=self.dms_status_var, bg=PANEL, fg=MUTED, anchor="w")
        self.dms_status.pack(anchor="w", pady=(6, 0))
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", pady=(8, 0))
        self.dms_ip_var = tk.StringVar()
        self.dms_port_var = tk.StringVar()
        self.app.kit.field(row, "DMS IP", self.dms_ip_var, 16)
        self.app.kit.field(row, "端口", self.dms_port_var, 8)
        actions = tk.Frame(card, bg=PANEL)
        actions.pack(anchor="w", pady=(8, 0))
        self.dms_read_btn = self.app.kit.button(actions, "读取", self.read_endpoint, "read", "blue")
        self.dms_write_btn = self.app.kit.button(actions, "下发", self.write_endpoint, "send", "green")
        for button in (self.dms_read_btn, self.dms_write_btn):
            button.pack(side="left", padx=(0, 4))

    def read_endpoint(self) -> None:
        host, user, password = self.app.login()
        if not host:
            messagebox.showwarning("读取 DMS", "请填写设备 IP")
            return
        self.app.start_device("dms_read", host, user, password, f"正在读取 {host} 的 DMS 配置…")

    def write_endpoint(self) -> None:
        host, user, password = self.app.login()
        ip = self.dms_ip_var.get().strip()
        port = self.dms_port_var.get().strip()
        if not host:
            messagebox.showwarning("下发 DMS", "请填写设备 IP")
            return
        if not ip or not port:
            messagebox.showwarning("下发 DMS", "请填写 DMS IP 和端口")
            return
        if not messagebox.askyesno(
            "下发 DMS",
            f"只修改 {host} 上 /etc/ipmi/chmc.conf 里的 wss 地址为 {ip} {port}，然后执行 systemctl restart chmc。继续？",
        ):
            return
        self.app.start_device("dms_write", host, user, password, f"正在下发 DMS {ip} {port} …", dms=(ip, port))
