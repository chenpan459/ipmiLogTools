"""交换板升级页：本机提供 TFTP，telnet 登录交换板下载并执行升级包。"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from device.switch_upgrade import (
    install_name,
    load_switch_devices,
    local_ip_toward,
    save_switch_devices,
)
from device.fetch import valid_ipv4
from ui.theme import AMBER, BG, GREEN, LINE, MUTED, PANEL, RED, ROSE, TEXT

DEFAULT_SWITCH = "172.21.65.27"


class SwitchPage:
    def __init__(self, app, notebook: ttk.Notebook) -> None:
        self.app = app
        self.frame = tk.Frame(notebook, bg=BG)
        notebook.add(self.frame, text="交换板升级", image=app.kit.icon("switch"), compound="left")
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(1, weight=1)
        self.image_var = tk.StringVar()
        self.swm_var = tk.BooleanVar(value=True)
        self.app_var = tk.BooleanVar(value=False)
        self.app_files: list[str] = []
        self.app_files_var = tk.StringVar()
        self.tftp_var = tk.StringVar()
        self.host_var = tk.StringVar()
        self.status_var = tk.StringVar(value="选择要升级的内容，添加交换板 IP，然后升级。")
        self._build()
        self._load_devices()

    def action_buttons(self) -> tuple[tk.Button, ...]:
        return (
            self.pick_btn, self.pick_app_btn, self.detect_btn, self.add_btn, self.remove_btn, self.upgrade_btn,
        )

    def show_status(self, message: str, color: str = MUTED) -> None:
        self.status_var.set(message)
        self.status.configure(fg=color)

    def show_output(self, text: str, *, ok: bool) -> None:
        self.output.delete("1.0", "end")
        self.output.insert("1.0", text)
        self.show_status("交换板升级命令已执行" if ok else "有交换板升级失败", GREEN if ok else RED)

    def _build(self) -> None:
        outer, card = self.app.kit.card(self.frame, ROSE)
        outer.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 8))
        self.app.kit.heading(card, "交换板升级", "switch", ROSE)
        self.app.kit.caption(
            card,
            "本机作为 TFTP 服务器提供升级包，telnet 以 root 登录交换板。"
            "SWM：tftp -g -r 升级包 本机IP，再 chmod 777 升级包 && ./升级包。"
            "APP：cd /com && ./update-app.sh 本机IP force，升级完成后执行 reboot 重启设备系统。"
            "两项都勾选时先升级 SWM，再升级 APP。"
            "需要允许本机 UDP 69 端口，并让交换板能访问本机 IP。",
        )
        self.status = tk.Label(card, textvariable=self.status_var, bg=PANEL, fg=MUTED, anchor="w")
        self.status.pack(anchor="w", pady=(8, 0))

        swm = tk.Frame(card, bg=PANEL)
        swm.pack(fill="x", pady=(12, 0))
        tk.Checkbutton(
            swm, text="升级 SWM 服务组件", variable=self.swm_var, bg=PANEL, fg=TEXT,
            activebackground=PANEL, selectcolor=PANEL, anchor="w", width=18,
        ).pack(side="left")
        self.app.kit.entry(swm, self.image_var, 42).pack(side="left", padx=(6, 6), ipady=4)
        self.pick_btn = self.app.kit.button(swm, "选择", self.pick_image, "box", "amber")
        self.pick_btn.pack(side="left")

        app_row = tk.Frame(card, bg=PANEL)
        app_row.pack(fill="x", pady=(8, 0))
        tk.Checkbutton(
            app_row, text="升级 APP", variable=self.app_var, bg=PANEL, fg=TEXT,
            activebackground=PANEL, selectcolor=PANEL, anchor="w", width=18,
        ).pack(side="left")
        self.app.kit.entry(app_row, self.app_files_var, 42, readonly=True).pack(side="left", padx=(6, 6), ipady=4)
        self.pick_app_btn = self.app.kit.button(app_row, "选择", self.pick_app_files, "box", "amber")
        self.pick_app_btn.pack(side="left")
        tk.Label(
            app_row, text="可选。升级脚本要从本机下载的文件，已有 TFTP 服务时可不选", bg=PANEL, fg=MUTED,
        ).pack(side="left", padx=(8, 0))

        tftp = tk.Frame(card, bg=PANEL)
        tftp.pack(fill="x", pady=(8, 0))
        tk.Label(tftp, text="本机 TFTP IP", bg=PANEL, fg=MUTED).pack(side="left")
        self.app.kit.entry(tftp, self.tftp_var, 18).pack(side="left", padx=(6, 6), ipady=4)
        self.detect_btn = self.app.kit.button(tftp, "自动获取", self.detect_ip, "read", "blue")
        self.detect_btn.pack(side="left")
        tk.Label(tftp, text="交换板通过这个地址下载升级包", bg=PANEL, fg=MUTED).pack(side="left", padx=(8, 0))

        devices = tk.Frame(card, bg=PANEL)
        devices.pack(fill="x", pady=(8, 0))
        tk.Label(devices, text="交换板 IP", bg=PANEL, fg=MUTED).pack(side="left")
        self.host_box = ttk.Combobox(devices, textvariable=self.host_var, width=18)
        self.host_box.pack(side="left", padx=(6, 6), ipady=2)
        self.add_btn = self.app.kit.button(devices, "添加", self.add_device, "send", "blue")
        self.remove_btn = self.app.kit.button(devices, "删除", self.remove_device, "unlink")
        self.add_btn.pack(side="left", padx=(0, 6))
        self.remove_btn.pack(side="left")

        self.devices = tk.Listbox(
            card, height=6, bg=PANEL, fg=TEXT, selectbackground="#e4eef8", selectforeground=TEXT,
            relief="flat", highlightthickness=1, highlightbackground=LINE, activestyle="none",
            font=self.app.ui_font, exportselection=False,
        )
        self.devices.pack(fill="x", pady=(8, 0))

        actions = tk.Frame(card, bg=PANEL)
        actions.pack(anchor="w", pady=(12, 0))
        self.upgrade_btn = self.app.kit.button(actions, "升级交换板", self.upgrade_all, "switch", "rose")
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
        hosts = load_switch_devices() or [DEFAULT_SWITCH]
        for host in hosts:
            self.devices.insert("end", host)
        self.host_box["values"] = hosts

    def _hosts(self) -> list[str]:
        return [str(self.devices.get(index)) for index in range(self.devices.size())]

    def pick_image(self) -> None:
        chosen = filedialog.askopenfilename(
            title="选择交换板升级包",
            initialdir=self.app.log_page.initial_dir(),
            filetypes=[("交换板升级包", "*.install"), ("全部文件", "*.*")],
        )
        if chosen:
            self.image_var.set(chosen)

    def detect_ip(self) -> None:
        hosts = self._hosts()
        if not hosts:
            messagebox.showwarning("自动获取", "请先添加交换板 IP")
            return
        try:
            ip = local_ip_toward(hosts[0])
        except (OSError, ValueError) as exc:
            messagebox.showwarning("自动获取", str(exc))
            return
        self.tftp_var.set(ip)
        self.show_status(f"本机 TFTP IP {ip}", GREEN)

    def add_device(self) -> None:
        try:
            host = valid_ipv4(self.host_var.get())
        except ValueError:
            messagebox.showwarning("添加交换板", "请填写正确的交换板 IP")
            return
        if host in self._hosts():
            self.show_status(f"{host} 已在列表中", AMBER)
            return
        self.devices.insert("end", host)
        self.host_var.set("")
        save_switch_devices(self._hosts())
        self.host_box["values"] = self._hosts()
        self.show_status(f"已添加 {host}", GREEN)

    def remove_device(self) -> None:
        selected = list(self.devices.curselection())
        if not selected:
            messagebox.showwarning("删除交换板", "请先选中要删除的交换板")
            return
        for index in reversed(selected):
            self.devices.delete(index)
        save_switch_devices(self._hosts())
        self.host_box["values"] = self._hosts()

    def pick_app_files(self) -> None:
        chosen = filedialog.askopenfilenames(
            title="选择交换板 APP 升级文件",
            initialdir=self.app.log_page.initial_dir(),
            filetypes=[("全部文件", "*.*")],
        )
        if chosen:
            self.app_files = [str(item) for item in chosen]
            self.app_files_var.set("；".join(self.app_files))

    def upgrade_all(self) -> None:
        do_swm = bool(self.swm_var.get())
        do_app = bool(self.app_var.get())
        image = self.image_var.get().strip() if do_swm else ""
        hosts = self._hosts()
        if not do_swm and not do_app:
            messagebox.showwarning("交换板升级", "请勾选要升级的内容")
            return
        name = ""
        if do_swm:
            if not image:
                messagebox.showwarning("交换板升级", "请选择 SWM 升级包")
                return
            if not Path(image).is_file():
                messagebox.showwarning("交换板升级", "SWM 升级包文件不存在")
                return
            try:
                name = install_name(image)
            except ValueError as exc:
                messagebox.showwarning("交换板升级", str(exc))
                return
        app_files = list(self.app_files) if do_app else []
        for item in app_files:
            try:
                install_name(item)
            except ValueError as exc:
                messagebox.showwarning("交换板升级", f"{Path(item).name}：{exc}")
                return
            if not Path(item).is_file():
                messagebox.showwarning("交换板升级", f"APP 文件不存在：{Path(item).name}")
                return
        if not hosts:
            messagebox.showwarning("交换板升级", "请添加至少一块交换板")
            return
        if not self.tftp_var.get().strip():
            self.detect_ip()
        try:
            local_ip = valid_ipv4(self.tftp_var.get())
        except ValueError:
            messagebox.showwarning("交换板升级", "请填写本机 TFTP IP")
            return
        listed = "\n".join(hosts)
        steps = []
        if do_swm:
            steps.append(f"SWM 服务组件（{name}）")
        if do_app:
            steps.append(f"APP（cd /com && ./update-app.sh {local_ip} force，完成后执行 reboot 重启设备系统）")
        served = ([name] if name else []) + [Path(item).name for item in app_files]
        serving = f"本机 {local_ip} 将作为 TFTP 服务器提供：{'、'.join(served)}。\n" if served else ""
        if not messagebox.askyesno(
            "交换板升级",
            f"{serving}依次 telnet 登录以下 {len(hosts)} 块交换板，用 root 登录后升级："
            f"{'，再 '.join(steps)}。\n{listed}\n继续？",
        ):
            return
        save_switch_devices(hosts)
        self.output.delete("1.0", "end")
        self.show_status(f"正在升级 {len(hosts)} 块交换板…", MUTED)
        self.app.start_device(
            "switch_upgrade", hosts[0], "", "",
            f"正在升级交换板 {hosts[0]}（1/{len(hosts)}）…",
            image, hosts=tuple(hosts), command=local_ip,
            options={"app": do_app, "app_files": app_files},
        )
