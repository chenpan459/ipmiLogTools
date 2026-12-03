"""刀片控制页：按命名规则生成产品名，并读写刀片 FRU。"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from device.fetch import (
    BLADE_CORE_PROCESSORS,
    BLADE_CPUS,
    BLADE_FRU_DEFAULTS,
    BLADE_POSITIONS,
    BLADE_RESOLUTIONS,
    BLADE_SERIES,
    BLADE_ULTRA_PROCESSORS,
    INTEL_BLADE_CPUS,
    blade_fru_read_command,
    blade_fru_write_command,
    compose_blade_pname,
    parse_blade_pname,
    parse_fru_fields,
)
from ui.theme import BG, LINE, GREEN, MUTED, PANEL, RED, TEXT


class BladePage:
    def __init__(self, app, notebook: ttk.Notebook) -> None:
        self.app = app
        self.frame = tk.Frame(notebook, bg=BG)
        notebook.add(self.frame, text="刀片控制", image=app.kit.icon("blade"), compound="left")
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(1, weight=1)
        self._blade_rule_lock = False
        self._blade_pname_error = ""
        self._build()

    def action_buttons(self) -> tuple[tk.Button, tk.Button]:
        return (self.blade_read_btn, self.blade_write_btn)

    def show_output(self, text: str) -> None:
        self.blade_output.delete("1.0", "end")
        if text:
            self.blade_output.insert("end", text)

    def apply_fields(self, text: str) -> None:
        fields = parse_fru_fields(text, prefer="board")
        for key, variable in (
            ("mfg", self.blade_mfg_var),
            ("serial", self.blade_serial_var),
            ("atag", self.blade_atag_var),
        ):
            if fields.get(key):
                variable.set(fields[key])
        if fields.get("pname"):
            self._load_blade_pname(fields["pname"])

    def _resolution_label(self, code: str) -> str:
        for value, label in BLADE_RESOLUTIONS:
            if value == code:
                return f"{value} {label}"
        return code

    def _position_label(self, code: str) -> str:
        if not code:
            return "不填"
        for value, label in BLADE_POSITIONS:
            if value == code:
                return f"{value} {label}"
        return code

    def _code(self, text: str) -> str:
        token = text.strip().split(" ", 1)[0]
        return "" if token in {"", "无", "不填"} else token

    def _on_blade_rule(self, *_args) -> None:
        if self._blade_rule_lock:
            return
        self._blade_rule_lock = True
        try:
            self._tune_blade_rules()
        finally:
            self._blade_rule_lock = False
        self._refresh_blade_pname()

    def _tune_blade_rules(self) -> None:
        cpu = self.blade_cpu_var.get().strip().upper()
        if cpu in INTEL_BLADE_CPUS:
            values = BLADE_CORE_PROCESSORS if cpu in {"I3", "I5", "I7"} else BLADE_ULTRA_PROCESSORS
            current = self.blade_processor_var.get().strip().upper()
            if current in {*BLADE_CORE_PROCESSORS, *BLADE_ULTRA_PROCESSORS} and current not in values:
                self.blade_processor_var.set("")
            self.blade_processor_box.configure(state="normal", values=("",) + values)
        else:
            self.blade_processor_var.set("")
            self.blade_processor_box.configure(state="disabled")
        if self.blade_series_var.get().strip().upper() == "BCU":
            self.blade_type_box.configure(state="normal", values=("无", "1", "2", "3", "4", "5"))
        else:
            self.blade_type_box.configure(state="readonly", values=("无", "1", "2", "3"))
            if self._code(self.blade_type_var.get()) not in {"", "1", "2", "3"}:
                self.blade_type_var.set("无")

    def _refresh_blade_pname(self) -> None:
        try:
            name = compose_blade_pname(**self._blade_rule_parts())
        except ValueError as exc:
            self._blade_pname_error = str(exc)
            self.blade_pname_var.set("")
            self.blade_pname_hint.set(str(exc))
            return
        self._blade_pname_error = ""
        self.blade_pname_var.set(name)
        self.blade_pname_hint.set("")

    def _blade_rule_parts(self) -> dict[str, str | bool]:
        position = self._code(self.blade_pos_var.get())
        return {
            "series": self.blade_series_var.get(),
            "type_code": self._code(self.blade_type_var.get()),
            "cpu": self.blade_cpu_var.get(),
            "processor": self.blade_processor_var.get(),
            "memory": self.blade_mem_var.get(),
            "disk_value": self.blade_disk_var.get(),
            "disk_unit": self.blade_disk_unit_var.get(),
            "gpu": self.blade_gpu_var.get(),
            "resolution": self._code(self.blade_res_var.get()),
            "height": self.blade_height_var.get() if position else "",
            "blades": self.blade_count_var.get() if position else "",
            "position": position,
            "shared": bool(self.blade_shared_var.get()),
        }

    def _load_blade_pname(self, text: str) -> None:
        try:
            parts = parse_blade_pname(text)
        except ValueError:
            self._blade_pname_error = ""
            self.blade_pname_var.set(text)
            self.blade_pname_hint.set("读到的产品名不在规则内，改上面的选项后会按规则重新生成")
            return
        self._blade_rule_lock = True
        try:
            self.blade_series_var.set(str(parts["series"]))
            self.blade_type_var.set(str(parts["type_code"] or "无"))
            self.blade_cpu_var.set(str(parts["cpu"]))
            self.blade_processor_var.set(str(parts["processor"]))
            self.blade_mem_var.set(str(parts["memory"]))
            self.blade_disk_var.set(str(parts["disk_value"]))
            self.blade_disk_unit_var.set(str(parts["disk_unit"]))
            self.blade_gpu_var.set(str(parts["gpu"]))
            self.blade_res_var.set(self._resolution_label(str(parts["resolution"])))
            self.blade_height_var.set(str(parts["height"]))
            self.blade_count_var.set(str(parts["blades"]))
            self.blade_pos_var.set(self._position_label(str(parts["position"])))
            self.blade_shared_var.set(bool(parts["shared"]))
            self._tune_blade_rules()
            self.blade_processor_var.set(str(parts["processor"]))
        finally:
            self._blade_rule_lock = False
        self.blade_pname_var.set(compose_blade_pname(**parts))
        self._blade_pname_error = ""
        self.blade_pname_hint.set("")

    def _build(self) -> None:
        blade = tk.Frame(self.frame, bg=PANEL, padx=12, pady=10, highlightthickness=1, highlightbackground="#8d7cc4")
        blade.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 4))
        tk.Label(
            blade, text="刀片 FRU", bg=PANEL, fg="#62489e", image=self.app.kit.icon("blade"), compound="left",
            font=(self.app.ui_font[0], 11, "bold"),
        ).pack(anchor="w")
        blade_defaults = BLADE_FRU_DEFAULTS
        parts = parse_blade_pname(blade_defaults["pname"])
        self.blade_slot_var = tk.StringVar(value=blade_defaults["slot"])
        self.blade_mfg_var = tk.StringVar(value=blade_defaults["mfg"])
        self.blade_pname_var = tk.StringVar(value=blade_defaults["pname"])
        self.blade_pname_hint = tk.StringVar(value="")
        self.blade_serial_var = tk.StringVar(value=blade_defaults["serial"])
        self.blade_atag_var = tk.StringVar(value=blade_defaults["atag"])
        self.blade_series_var = tk.StringVar(value=str(parts["series"]))
        self.blade_type_var = tk.StringVar(value=str(parts["type_code"] or "无"))
        self.blade_cpu_var = tk.StringVar(value=str(parts["cpu"]))
        self.blade_processor_var = tk.StringVar(value=str(parts["processor"]))
        self.blade_mem_var = tk.StringVar(value=str(parts["memory"]))
        self.blade_disk_var = tk.StringVar(value=str(parts["disk_value"]))
        self.blade_disk_unit_var = tk.StringVar(value=str(parts["disk_unit"]))
        self.blade_gpu_var = tk.StringVar(value=str(parts["gpu"]))
        self.blade_res_var = tk.StringVar(value=self._resolution_label(str(parts["resolution"])))
        self.blade_height_var = tk.StringVar(value=str(parts["height"]))
        self.blade_count_var = tk.StringVar(value=str(parts["blades"]))
        self.blade_pos_var = tk.StringVar(value=self._position_label(str(parts["position"])))
        self.blade_shared_var = tk.BooleanVar(value=bool(parts["shared"]))

        rule_bg = "#f7f4fc"
        preview_bg = "#f3faf6"
        rule = tk.Frame(blade, bg=rule_bg, padx=10, pady=8, highlightthickness=1, highlightbackground="#c4b6e0")
        rule.pack(fill="x", padx=(16, 0), pady=(10, 0))
        tk.Label(rule, text="产品名规则", bg=rule_bg, fg="#62489e", font=(self.app.ui_font[0], 10, "bold")).pack(anchor="w")
        tk.Label(
            rule,
            text="按下面的选项生成产品名。留空的可选项不写入。",
            bg=rule_bg, fg=MUTED, anchor="w",
        ).pack(anchor="w", pady=(2, 0))
        row = tk.Frame(rule, bg=rule_bg)
        row.pack(fill="x", pady=(8, 0))
        self.app.kit.choice(row, "系列", self.blade_series_var, 6, BLADE_SERIES, rule_bg)
        self.blade_type_box = self.app.kit.choice(row, "类型码", self.blade_type_var, 4, ("无", "1", "2", "3"), rule_bg)
        self.app.kit.choice(row, "CPU", self.blade_cpu_var, 8, BLADE_CPUS, rule_bg)
        self.blade_processor_box = self.app.kit.choice(row, "处理器", self.blade_processor_var, 10, ("",) + BLADE_CORE_PROCESSORS, rule_bg)
        self.blade_processor_box.configure(state="normal")
        row = tk.Frame(rule, bg=rule_bg)
        row.pack(fill="x", pady=(8, 0))
        self.app.kit.field(row, "内存GB", self.blade_mem_var, 6, rule_bg)
        self.app.kit.field(row, "磁盘", self.blade_disk_var, 6, rule_bg)
        self.app.kit.choice(row, "", self.blade_disk_unit_var, 3, ("G", "T"), rule_bg)
        self.app.kit.field(row, "显卡", self.blade_gpu_var, 12, rule_bg)
        self.app.kit.choice(row, "分辨率", self.blade_res_var, 8, tuple(self._resolution_label(code) for code, _label in BLADE_RESOLUTIONS), rule_bg)
        row = tk.Frame(rule, bg=rule_bg)
        row.pack(fill="x", pady=(8, 0))
        self.app.kit.field(row, "机箱U", self.blade_height_var, 4, rule_bg)
        self.app.kit.field(row, "刀片数", self.blade_count_var, 4, rule_bg)
        self.app.kit.choice(row, "插板", self.blade_pos_var, 8, ("不填",) + tuple(self._position_label(code) for code, _label in BLADE_POSITIONS), rule_bg)
        tk.Checkbutton(
            row, text="非独享 S", variable=self.blade_shared_var, bg=rule_bg, fg=TEXT,
            activebackground=rule_bg, activeforeground=TEXT, selectcolor=PANEL,
        ).pack(side="left")

        preview = tk.Frame(blade, bg=preview_bg, padx=10, pady=8, highlightthickness=1, highlightbackground="#8fbfa8")
        preview.pack(fill="x", padx=(16, 0), pady=(8, 0))
        tk.Label(preview, text="生成的 FRU", bg=preview_bg, fg=GREEN, font=(self.app.ui_font[0], 10, "bold")).pack(anchor="w")
        row = tk.Frame(preview, bg=preview_bg)
        row.pack(fill="x", pady=(8, 0))
        self.app.kit.field(row, "槽位", self.blade_slot_var, 6, preview_bg)
        self.app.kit.field(row, "厂家", self.blade_mfg_var, 14, preview_bg)
        row = tk.Frame(preview, bg=preview_bg)
        row.pack(fill="x", pady=(8, 0))
        tk.Label(row, text="产品名", bg=preview_bg, fg=TEXT).pack(side="left")
        name = tk.Entry(
            row, textvariable=self.blade_pname_var, bg=preview_bg, fg=GREEN, readonlybackground=preview_bg,
            relief="flat", width=46, highlightthickness=1, highlightbackground=LINE, highlightcolor=GREEN,
            state="readonly", font=(self.app.ui_font[0], 11, "bold"),
        )
        name.pack(side="left", padx=(6, 12), ipady=4)
        self.blade_pname_hint_label = tk.Label(
            preview, textvariable=self.blade_pname_hint, bg=preview_bg, fg=RED, anchor="w", justify="left", wraplength=980,
        )
        self.blade_pname_hint_label.pack(anchor="w", pady=(4, 0))
        row = tk.Frame(preview, bg=preview_bg)
        row.pack(fill="x", pady=(8, 0))
        self.app.kit.field(row, "序列号", self.blade_serial_var, 20, preview_bg)
        self.app.kit.field(row, "资产标签", self.blade_atag_var, 16, preview_bg)
        actions = tk.Frame(preview, bg=preview_bg)
        actions.pack(anchor="w", pady=(8, 0))
        self.blade_read_btn = self.app.kit.button(actions, "读取", self.read_fru, "read", "blue")
        self.blade_write_btn = self.app.kit.button(actions, "下发", self.write_fru, "send", "green")
        for button in (self.blade_read_btn, self.blade_write_btn):
            button.pack(side="left", padx=(0, 4))
        for variable in (
            self.blade_series_var, self.blade_type_var, self.blade_cpu_var, self.blade_processor_var,
            self.blade_mem_var, self.blade_disk_var, self.blade_disk_unit_var, self.blade_gpu_var,
            self.blade_res_var, self.blade_height_var, self.blade_count_var, self.blade_pos_var,
        ):
            variable.trace_add("write", self._on_blade_rule)
        self.blade_shared_var.trace_add("write", self._on_blade_rule)
        self._tune_blade_rules()
        self.blade_output = self.app.kit.fru_result(self.frame, self.app.mono)

    def read_fru(self) -> None:
        host, user, password = self.app.login()
        if not host:
            messagebox.showwarning("读取刀片 FRU", "请填写设备 IP")
            return
        try:
            command = blade_fru_read_command(self.blade_slot_var.get())
        except ValueError as exc:
            messagebox.showwarning("读取刀片 FRU", str(exc))
            return
        self.app.start_device("fru_blade_read", host, user, password, f"正在读取槽位 {self.blade_slot_var.get().strip()} 的 FRU…", command=command)

    def write_fru(self) -> None:
        host, user, password = self.app.login()
        if not host:
            messagebox.showwarning("下发刀片 FRU", "请填写设备 IP")
            return
        if self._blade_pname_error:
            messagebox.showwarning("下发刀片 FRU", self._blade_pname_error)
            return
        try:
            command = blade_fru_write_command(
                self.blade_slot_var.get(),
                self.blade_mfg_var.get(),
                self.blade_pname_var.get(),
                self.blade_serial_var.get(),
                self.blade_atag_var.get(),
            )
        except ValueError as exc:
            messagebox.showwarning("下发刀片 FRU", str(exc))
            return
        if not messagebox.askyesno("下发刀片 FRU", f"将在 {host} 上执行：\n{command}\n继续？"):
            return
        self.app.start_device("fru_blade_write", host, user, password, "正在下发刀片 FRU…", command=command)
