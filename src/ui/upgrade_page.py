"""升级页：选择一个升级包，对多台设备推送并升级。"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from device.fetch import (
    DEFAULT_HOST,
    DEFAULT_USER,
    load_hosts,
    load_upgrade_devices,
    package_name,
    package_version,
    save_upgrade_devices,
    valid_ipv4,
)
from ui.theme import AMBER, BG, GREEN, LINE, MUTED, PANEL, RED, TEXT


class UpgradePage:
    def __init__(self, app, notebook: ttk.Notebook) -> None:
        self.app = app
        self.frame = tk.Frame(notebook, bg=BG)
        notebook.add(self.frame, text="升级", image=app.kit.icon("upgrade"), compound="left")
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(1, weight=1)
        self.image_var = tk.StringVar()
        self.version_var = tk.StringVar()
        self.host_var = tk.StringVar()
        self.status_var = tk.StringVar(value="添加设备并选择升级包，然后一起升级。")
        self._build()
        self._load_devices()

    def action_buttons(self) -> tuple[tk.Button, ...]:
        return (self.pick_btn, self.add_btn, self.remove_btn, self.upgrade_btn)

    def show_status(self, message: str, color: str = MUTED) -> None:
        self.status_var.set(message)
        self.status.configure(fg=color)

    def show_progress(self, text: str) -> None:
        current = self.output.get("1.0", "end-1c")
        if current == text:
            return
        self.output.delete("1.0", "end")
        self.output.insert("1.0", text)
        self.output.see("end")

    def show_output(self, text: str, *, ok: bool) -> None:
        self.show_progress(text)
        self.show_status("升级成功" if ok else "有设备升级失败", GREEN if ok else RED)

    def _build(self) -> None:
        outer, card = self.app.kit.card(self.frame, AMBER)
        outer.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 8))
        self.app.kit.heading(card, "批量升级", "upgrade", AMBER)
        self.app.kit.caption(
            card,
            "使用顶部的用户和密码。升级前记录每台设备的 DMS 地址，推送升级包并执行 updateEngine。"
            "设备重启后读取机框版本，与下面的版本号一致才算升级成功，再把 DMS 地址写回并执行 systemctl restart chmc。",
        )
        self.status = tk.Label(card, textvariable=self.status_var, bg=PANEL, fg=MUTED, anchor="w")
        self.status.pack(anchor="w", pady=(8, 0))

        package = tk.Frame(card, bg=PANEL)
        package.pack(fill="x", pady=(12, 0))
        tk.Label(package, text="升级包", bg=PANEL, fg=MUTED).pack(side="left")
        self.app.kit.entry(package, self.image_var, 42).pack(side="left", padx=(6, 6), ipady=4)
        self.pick_btn = self.app.kit.button(package, "选择", self.pick_image, "box", "amber")
        self.pick_btn.pack(side="left")
        version = tk.Frame(card, bg=PANEL)
        version.pack(fill="x", pady=(8, 0))
        tk.Label(version, text="版本号", bg=PANEL, fg=MUTED).pack(side="left")
        self.app.kit.entry(version, self.version_var, 18).pack(side="left", padx=(6, 6), ipady=4)
        tk.Label(version, text="只对比后三段，2.1.2.18 与 1.2.18 一致", bg=PANEL, fg=MUTED).pack(side="left")

        devices = tk.Frame(card, bg=PANEL)
        devices.pack(fill="x", pady=(12, 0))
        tk.Label(devices, text="设备", bg=PANEL, fg=MUTED).pack(side="left")
        self.host_box = ttk.Combobox(devices, textvariable=self.host_var, width=18, values=load_hosts() or [DEFAULT_HOST])
        self.host_box.pack(side="left", padx=(6, 6), ipady=2)
        self.add_btn = self.app.kit.button(devices, "添加", self.add_device, "send", "blue")
        self.remove_btn = self.app.kit.button(devices, "删除", self.remove_device, "unlink")
        self.add_btn.pack(side="left", padx=(0, 6))
        self.remove_btn.pack(side="left")

        self.devices = tk.Listbox(
            card, height=8, bg=PANEL, fg=TEXT, selectbackground="#e4eef8", selectforeground=TEXT,
            relief="flat", highlightthickness=1, highlightbackground=LINE, activestyle="none",
            font=self.app.ui_font, exportselection=False,
        )
        self.devices.pack(fill="x", pady=(8, 0))

        actions = tk.Frame(card, bg=PANEL)
        actions.pack(anchor="w", pady=(12, 0))
        self.upgrade_btn = self.app.kit.button(actions, "一起升级", self.upgrade_all, "upgrade", "amber")
        self.upgrade_btn.pack(side="left")

        result_outer, result = self.app.kit.card(self.frame, "")
        result_outer.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 16))
        result.columnconfigure(0, weight=1)
        result.rowconfigure(1, weight=1)
        tk.Label(result, text="执行结果", bg=PANEL, fg=TEXT, font=(self.app.ui_font[0], 12, "bold")).grid(row=0, column=0, sticky="w")
        self.output = tk.Text(
            result, height=8, bg="#f7f9fb", fg=TEXT, relief="flat", wrap="word",
            font=self.app.ui_font, highlightthickness=1, highlightbackground=LINE, padx=8, pady=6,
        )
        self.output.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        self.app.kit.selectable(self.output)

    def _load_devices(self) -> None:
        hosts = load_upgrade_devices()
        if not hosts:
            hosts = [load_hosts()[0] if load_hosts() else DEFAULT_HOST]
        for host in hosts:
            self.devices.insert("end", host)

    def _hosts(self) -> list[str]:
        return [str(self.devices.get(index)) for index in range(self.devices.size())]

    def pick_image(self) -> None:
        chosen = filedialog.askopenfilename(
            title="选择升级包",
            initialdir=self.app.log_page.initial_dir(),
            filetypes=[("升级包", "*.img"), ("全部文件", "*.*")],
        )
        if chosen:
            self._apply_image(chosen)

    def _apply_image(self, chosen: str) -> None:
        self.image_var.set(chosen)
        try:
            self.version_var.set(package_version(chosen))
            self.show_status(f"升级版本号 {self.version_var.get()}", GREEN)
        except ValueError:
            self.version_var.set("")
            self.show_status("文件名里没有版本号，请填写升级版本号", AMBER)

    def add_device(self) -> None:
        try:
            host = valid_ipv4(self.host_var.get())
        except ValueError:
            messagebox.showwarning("添加设备", "请填写正确的设备 IP")
            return
        if host in self._hosts():
            self.show_status(f"{host} 已在列表中", AMBER)
            return
        self.devices.insert("end", host)
        self.host_var.set("")
        save_upgrade_devices(self._hosts())
        self.host_box["values"] = load_hosts() or [DEFAULT_HOST]
        self.show_status(f"已添加 {host}", GREEN)

    def remove_device(self) -> None:
        selected = list(self.devices.curselection())
        if not selected:
            messagebox.showwarning("删除设备", "请先选中要删除的设备")
            return
        for index in reversed(selected):
            self.devices.delete(index)
        save_upgrade_devices(self._hosts())

    def upgrade_all(self) -> None:
        image = self.image_var.get().strip()
        hosts = self._hosts()
        if not image:
            messagebox.showwarning("一起升级", "请选择升级包")
            return
        if not Path(image).is_file():
            messagebox.showwarning("一起升级", "升级包文件不存在")
            return
        try:
            name = package_name(image)
        except ValueError as exc:
            messagebox.showwarning("一起升级", str(exc))
            return
        expected = self.version_var.get().strip()
        if not expected:
            try:
                expected = package_version(image)
            except ValueError as exc:
                messagebox.showwarning("一起升级", str(exc))
                return
            self.version_var.set(expected)
        if not hosts:
            messagebox.showwarning("一起升级", "请添加至少一台设备")
            return
        user = self.app.user_var.get().strip() or DEFAULT_USER
        password = self.app.password_var.get()
        listed = "\n".join(hosts)
        if not messagebox.askyesno(
            "一起升级",
            f"将把 {name}（版本 {expected}）推送到以下 {len(hosts)} 台设备。\n"
            "升级前记录每台的 DMS 地址。设备重启后，版本号与升级包一致才写回 DMS，并执行 systemctl restart chmc。\n"
            f"{listed}\n继续？",
        ):
            return
        save_upgrade_devices(hosts)
        self.output.delete("1.0", "end")
        self.show_status(f"正在升级 {len(hosts)} 台设备…", MUTED)
        self.app.start_device(
            "upgrade_many", hosts[0], user, password,
            f"正在升级 {hosts[0]}（1/{len(hosts)}）…",
            image, hosts=tuple(hosts), version=expected,
        )
