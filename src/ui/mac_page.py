"""烧录 MAC 页：读取并写入设备的 VENDOR_LAN_MAC_ID。"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from device.lan_mac import normalize_mac, second_from_eth0
from ui.theme import BG, GREEN, LINE, MUTED, PANEL, RED, TEXT

TEAL = "#0f6b62"


class MacPage:
    def __init__(self, app, notebook: ttk.Notebook) -> None:
        self.app = app
        self.frame = tk.Frame(notebook, bg=BG)
        notebook.add(self.frame, text="烧录MAC", image=app.kit.icon("mac"), compound="left")
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(1, weight=1)
        self.status_var = tk.StringVar(value="先读取当前 MAC，再填写要烧录的地址。")
        self._build()

    def action_buttons(self) -> tuple[tk.Button, ...]:
        return (self.read_btn, self.generate_btn, self.burn_btn)

    def show_status(self, message: str, color: str = MUTED) -> None:
        self.status_var.set(message)
        self.status.configure(fg=color)

    def show_read(self, info: dict, text: str) -> None:
        self.stored_eth0_var.set(info["eth0"])
        self.stored_second_var.set(info["second"])
        live = "，".join(f"{name} {mac}" for name, mac in info["live"])
        self.live_var.set(live or "没有读到网口地址")
        self.eth0_var.set(info["eth0"])
        self.second_var.set(info["second"])
        self._show_output(text)
        self.show_status(f"已读取 eth0 {info['eth0']}，eth1 {info['second']}", GREEN)

    def show_output(self, text: str, *, ok: bool) -> None:
        self._show_output(text)
        if ok:
            self.stored_eth0_var.set(self.eth0_var.get())
            self.stored_second_var.set(self.second_var.get())
        self.show_status("MAC 烧录成功" if ok else "MAC 烧录失败", GREEN if ok else RED)

    def show_error(self, message: str) -> None:
        self._show_output(message)
        self.show_status(message, RED)

    def _show_output(self, text: str) -> None:
        self.output.delete("1.0", "end")
        if text:
            self.output.insert("1.0", text)

    def _build(self) -> None:
        outer, card = self.app.kit.card(self.frame, TEAL)
        outer.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 8))
        self.app.kit.heading(card, "烧录 MAC 地址", "mac", TEAL)
        self.app.kit.caption(
            card,
            "使用顶部的设备 IP、用户和密码，通过 SSH 登录。"
            "VENDOR_LAN_MAC_ID 共 12 字节：前 6 字节是 eth0 的 MAC，后 6 字节是 eth1 的 MAC。两路可以相同。"
            "只改 eth0 时，eth1 保持读取到的地址。"
            "写入命令是 vendor_storage -w VENDOR_LAN_MAC_ID -t hex -i 后跟 24 位十六进制，不要加冒号。"
            "写完先读回确认，一致后再 reboot。重启后 U-Boot 才会把新 MAC 填进设备树。",
        )
        self.status = tk.Label(card, textvariable=self.status_var, bg=PANEL, fg=MUTED, anchor="w")
        self.status.pack(anchor="w", pady=(8, 0))

        current = tk.Frame(card, bg=PANEL)
        current.pack(fill="x", pady=(12, 0))
        self.stored_eth0_var = tk.StringVar()
        self.stored_second_var = tk.StringVar()
        self.live_var = tk.StringVar()
        tk.Label(current, text="当前 eth0", bg=PANEL, fg=MUTED).pack(side="left")
        self.app.kit.entry(current, self.stored_eth0_var, 20, readonly=True).pack(side="left", padx=(6, 14), ipady=4)
        tk.Label(current, text="当前 eth1", bg=PANEL, fg=MUTED).pack(side="left")
        self.app.kit.entry(current, self.stored_second_var, 20, readonly=True).pack(side="left", padx=(6, 0), ipady=4)
        live = tk.Frame(card, bg=PANEL)
        live.pack(fill="x", pady=(8, 0))
        tk.Label(live, text="当前网口", bg=PANEL, fg=MUTED).pack(side="left")
        self.app.kit.entry(live, self.live_var, 48, readonly=True).pack(side="left", padx=(6, 0), ipady=4)

        edit = tk.Frame(card, bg=PANEL)
        edit.pack(fill="x", pady=(12, 0))
        self.eth0_var = tk.StringVar()
        self.second_var = tk.StringVar()
        self.app.kit.field(edit, "烧录 eth0", self.eth0_var, 20)
        self.app.kit.field(edit, "烧录 eth1", self.second_var, 20)
        self.generate_btn = self.app.kit.button(edit, "按 eth0 生成 eth1", self.generate_second, "read", "teal")
        self.generate_btn.pack(side="left")

        actions = tk.Frame(card, bg=PANEL)
        actions.pack(anchor="w", pady=(12, 0))
        self.read_btn = self.app.kit.button(actions, "读取", self.read_mac, "read", "blue")
        self.burn_btn = self.app.kit.button(actions, "烧录并重启", self.burn_mac, "send", "teal")
        self.read_btn.pack(side="left", padx=(0, 6))
        self.burn_btn.pack(side="left")

        result_outer, result = self.app.kit.card(self.frame, "")
        result_outer.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 16))
        result.columnconfigure(0, weight=1)
        result.rowconfigure(1, weight=1)
        tk.Label(result, text="执行结果", bg=PANEL, fg=TEXT, font=(self.app.ui_font[0], 12, "bold")).grid(
            row=0, column=0, sticky="w",
        )
        self.output = tk.Text(
            result, height=8, bg="#f7f9fb", fg=TEXT, relief="flat", wrap="word",
            font=self.app.ui_font, highlightthickness=1, highlightbackground=LINE, padx=8, pady=6,
        )
        self.output.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        self.app.kit.selectable(self.output)

    def generate_second(self) -> None:
        try:
            second = second_from_eth0(self.eth0_var.get())
        except ValueError as exc:
            messagebox.showwarning("生成 eth1 MAC", str(exc))
            return
        self.second_var.set(second)
        self.show_status(f"eth1 已按 eth0 生成：{second}", GREEN)

    def read_mac(self) -> None:
        host, user, password = self.app.login()
        if not host:
            messagebox.showwarning("读取 MAC", "请填写设备 IP")
            return
        self.show_status(f"正在读取 {host} 的 MAC…", MUTED)
        self.app.start_device("mac_read", host, user, password, f"正在读取 {host} 的 MAC…")

    def burn_mac(self) -> None:
        host, user, password = self.app.login()
        if not host:
            messagebox.showwarning("烧录 MAC", "请填写设备 IP")
            return
        try:
            eth0 = normalize_mac(self.eth0_var.get())
            second = normalize_mac(self.second_var.get())
        except ValueError as exc:
            messagebox.showwarning("烧录 MAC", str(exc))
            return
        payload = eth0.replace(":", "") + second.replace(":", "")
        current = ""
        if self.stored_eth0_var.get() and self.stored_second_var.get():
            current = f"当前 eth0 {self.stored_eth0_var.get()}，eth1 {self.stored_second_var.get()}。\n"
        if not messagebox.askyesno(
            "烧录 MAC",
            f"{current}将向 {host} 写入 eth0 {eth0}、eth1 {second}。\n"
            f"命令：vendor_storage -w VENDOR_LAN_MAC_ID -t hex -i {payload}\n"
            "写完读回确认，一致后执行 reboot。继续？",
        ):
            return
        self.eth0_var.set(eth0)
        self.second_var.set(second)
        self._show_output("")
        self.show_status(f"正在烧录 {host} 的 MAC…", MUTED)
        self.app.start_device(
            "mac_write", host, user, password, f"正在烧录 {host} 的 MAC…",
            options={"eth0": eth0, "second": second},
        )
