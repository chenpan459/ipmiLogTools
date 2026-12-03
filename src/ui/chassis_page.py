"""机框控制页：读写机框 FRU。"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from device.fetch import (
    CHASSIS_FRU_DEFAULTS,
    chassis_fru_read_command,
    chassis_fru_write_command,
    parse_fru_fields,
)
from ui.theme import BG, PANEL


class ChassisPage:
    def __init__(self, app, notebook: ttk.Notebook) -> None:
        self.app = app
        self.frame = tk.Frame(notebook, bg=BG)
        notebook.add(self.frame, text="机框控制", image=app.kit.icon("chassis"), compound="left")
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(1, weight=1)
        self._build()

    def action_buttons(self) -> tuple[tk.Button, tk.Button]:
        return (self.chassis_read_btn, self.chassis_write_btn)

    def show_output(self, text: str) -> None:
        self.chassis_output.delete("1.0", "end")
        if text:
            self.chassis_output.insert("end", text)

    def apply_fields(self, text: str) -> None:
        fields = parse_fru_fields(text)
        for key, variable in (
            ("mfg", self.chassis_mfg_var),
            ("pname", self.chassis_pname_var),
            ("serial", self.chassis_serial_var),
            ("atag", self.chassis_atag_var),
            ("mac1", self.chassis_mac1_var),
            ("mac2", self.chassis_mac2_var),
        ):
            if fields.get(key):
                variable.set(fields[key])

    def _build(self) -> None:
        chassis = tk.Frame(self.frame, bg=PANEL, padx=12, pady=10, highlightthickness=1, highlightbackground="#c4a15a")
        chassis.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 4))
        tk.Label(
            chassis, text="机框 FRU", bg=PANEL, fg="#0f6b62", image=self.app.kit.icon("chassis"), compound="left",
            font=(self.app.ui_font[0], 11, "bold"),
        ).pack(anchor="w")
        chassis_defaults = CHASSIS_FRU_DEFAULTS
        self.chassis_mfg_var = tk.StringVar(value=chassis_defaults["mfg"])
        self.chassis_pname_var = tk.StringVar(value=chassis_defaults["pname"])
        self.chassis_serial_var = tk.StringVar(value=chassis_defaults["serial"])
        self.chassis_atag_var = tk.StringVar(value=chassis_defaults["atag"])
        self.chassis_mac1_var = tk.StringVar(value=chassis_defaults["mac1"])
        self.chassis_mac2_var = tk.StringVar(value=chassis_defaults["mac2"])
        row = tk.Frame(chassis, bg=PANEL)
        row.pack(fill="x", pady=(8, 0))
        self.app.kit.field(row, "厂家", self.chassis_mfg_var, 14)
        self.app.kit.field(row, "产品名", self.chassis_pname_var, 18)
        self.app.kit.field(row, "序列号", self.chassis_serial_var, 20)
        row = tk.Frame(chassis, bg=PANEL)
        row.pack(fill="x", pady=(8, 0))
        self.app.kit.field(row, "资产标签", self.chassis_atag_var, 16)
        self.app.kit.field(row, "MAC1", self.chassis_mac1_var, 20)
        self.app.kit.field(row, "MAC2", self.chassis_mac2_var, 20)
        actions = tk.Frame(chassis, bg=PANEL)
        actions.pack(anchor="w", pady=(8, 0))
        self.chassis_read_btn = self.app.kit.button(actions, "读取", self.read_fru, "read", "blue")
        self.chassis_write_btn = self.app.kit.button(actions, "写入", self.write_fru, "pencil", "green")
        for button in (self.chassis_read_btn, self.chassis_write_btn):
            button.pack(side="left", padx=(0, 4))
        self.chassis_output = self.app.kit.fru_result(self.frame, self.app.mono)

    def read_fru(self) -> None:
        host, user, password = self.app.login()
        if not host:
            messagebox.showwarning("读取机框 FRU", "请填写设备 IP")
            return
        command = chassis_fru_read_command()
        self.app.start_device("fru_chassis_read", host, user, password, "正在读取机框 FRU…", command=command)

    def write_fru(self) -> None:
        host, user, password = self.app.login()
        if not host:
            messagebox.showwarning("写入机框 FRU", "请填写设备 IP")
            return
        try:
            command = chassis_fru_write_command(
                self.chassis_mfg_var.get(),
                self.chassis_pname_var.get(),
                self.chassis_serial_var.get(),
                self.chassis_atag_var.get(),
                self.chassis_mac1_var.get(),
                self.chassis_mac2_var.get(),
            )
        except ValueError as exc:
            messagebox.showwarning("写入机框 FRU", str(exc))
            return
        if not messagebox.askyesno("写入机框 FRU", f"将在 {host} 上执行：\n{command}\n继续？"):
            return
        self.app.start_device("fru_chassis_write", host, user, password, "正在写入机框 FRU…", command=command)
