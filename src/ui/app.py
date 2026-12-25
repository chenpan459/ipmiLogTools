"""主窗口：标题、设备栏，以及各分页。"""

from __future__ import annotations

import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from device.fetch import (
    DEFAULT_HOST,
    DEFAULT_PASSWORD,
    DEFAULT_USER,
    fetch_logs,
    load_hosts,
    push_image,
    read_chassis_version,
    read_dms_endpoint,
    read_version_after_reboot,
    remember_host,
    run_fru_command,
    start_upgrade,
    valid_ipv4,
    versions_match,
    write_dms_endpoint,
)
from device.lan_mac import burn_lan_mac, format_read, read_lan_mac
from device.switch_upgrade import upgrade_switches
from winutil.win_shell import install_windows_drop
from ui.blade_page import BladePage
from ui.chassis_page import ChassisPage
from ui.dms_page import DmsPage
from ui.mac_page import MacPage
from ui.ssh_page import SshPage
from ui.switch_page import SwitchPage
from ui.upgrade_page import UpgradePage
from ui.jobs import Analyzer
from ui.kit import UiKit
from ui.log_page import LogPage
from ui.theme import APP_NAME, BG, BLUE, GREEN, LINE, LINK_BG, MUTED, PANEL, PANEL2, TEXT, VERSION, asset_path


class DesktopApp:
    def __init__(self, root: tk.Tk, log_path: Path | None, auto: bool) -> None:
        self.root = root
        self.engine = Analyzer()
        self._device_lock = threading.Lock()
        self._device_state = "idle"
        self._device_message = ""
        self._device_error = ""
        self._device_dest = ""
        self._device_version = ""
        self._device_kind = ""
        self._device_host = ""
        self._device_dms_ip = ""
        self._device_dms_port = ""
        self._device_report = ""
        self._device_mac: dict | None = None
        self._linked_host = ""
        self.ui_font = ("Microsoft YaHei UI", 10) if sys.platform == "win32" else ("TkDefaultFont", 10)
        self.mono = ("Consolas", 10) if sys.platform == "win32" else ("TkFixedFont", 10)
        self.kit = UiKit(root, self.ui_font)

        root.title(f"{APP_NAME} {VERSION}")
        self._set_window_icon()
        root.geometry("1440x820")
        root.minsize(1100, 640)
        root.configure(bg=BG)
        root.option_add("*Font", self.ui_font)
        self._style()
        self.kit.install_entry_clipboard()
        self._build(log_path)
        if auto and log_path is not None and log_path.exists():
            self.log_page.analyze(str(log_path))
        else:
            self.set_status("选择目录或文件，也可以把目录拖到窗口")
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
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, rowheight=32, borderwidth=0, font=self.ui_font)
        style.configure("Treeview.Heading", background=PANEL2, foreground=MUTED, relief="flat", font=(self.ui_font[0], self.ui_font[1], "bold"))
        style.map("Treeview", background=[("selected", "#e4eef8")], foreground=[("selected", TEXT)])
        style.configure("TCombobox", fieldbackground=PANEL, background=PANEL, foreground=TEXT, arrowcolor=MUTED, padding=(6, 4), bordercolor=LINE)
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", PANEL)],
            foreground=[("readonly", TEXT)],
            selectbackground=[("readonly", "#e4eef8")],
            selectforeground=[("readonly", TEXT)],
        )
        style.configure("Vertical.TScrollbar", background="#c5d0dc", troughcolor=BG, bordercolor=BG, arrowcolor=MUTED)
        style.configure("Horizontal.TScrollbar", background="#c5d0dc", troughcolor=BG, bordercolor=BG, arrowcolor=MUTED)
        style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(16, 10, 16, 0))
        style.configure(
            "TNotebook.Tab", background=PANEL, foreground=TEXT, padding=(14, 6, 14, 6),
            font=self.ui_font, borderwidth=1, relief="flat",
        )
        # 选中时主题会加内边距和 expand，页签会变高。两边都固定成同一尺寸。
        same = (14, 6, 14, 6)
        style.map(
            "TNotebook.Tab",
            background=[("selected", "#d5dbe2"), ("!selected", PANEL)],
            foreground=[("selected", TEXT), ("!selected", TEXT)],
            padding=[("selected", same), ("!selected", same)],
            expand=[("selected", (0, 0, 0, 0)), ("!selected", (0, 0, 0, 0))],
            lightcolor=[("selected", "#d5dbe2"), ("!selected", PANEL)],
            darkcolor=[("selected", "#d5dbe2"), ("!selected", PANEL)],
            bordercolor=[("selected", LINE), ("!selected", LINE)],
        )
        style.layout(
            "TNotebook.Tab",
            [
                ("Notebook.tab", {
                    "sticky": "nswe",
                    "children": [
                        ("Notebook.padding", {
                            "side": "top",
                            "sticky": "nswe",
                            "children": [
                                ("Notebook.label", {"side": "left", "sticky": ""}),
                            ],
                        })
                    ],
                })
            ],
        )

    def _build(self, log_path: Path | None) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(2, weight=1)

        header = tk.Frame(self.root, bg=PANEL)
        header.grid(row=0, column=0, sticky="ew")
        tk.Frame(header, bg=LINE, height=1).pack(side="bottom", fill="x")
        tk.Frame(header, bg=BLUE, width=4).pack(side="left", fill="y")
        bar = tk.Frame(header, bg=PANEL, padx=16, pady=12)
        bar.pack(side="left", fill="x", expand=True)
        tk.Label(bar, text=APP_NAME, bg=PANEL, fg=TEXT, font=(self.ui_font[0], 15, "bold")).pack(side="left")
        tk.Label(bar, text=f"v{VERSION}", bg=PANEL, fg=MUTED).pack(side="left", padx=(8, 0))
        self.path_var = tk.StringVar()
        tk.Label(bar, textvariable=self.path_var, bg=PANEL, fg=MUTED, anchor="w").pack(side="left", fill="x", expand=True, padx=16)
        self.status_var = tk.StringVar(value="")
        self.status_label = tk.Label(bar, textvariable=self.status_var, bg=PANEL, fg=MUTED, font=self.ui_font)
        self.status_label.pack(side="left", padx=(0, 12))
        self.kit.button(bar, "选择目录", self.pick_dir, "folder", "blue").pack(side="left", padx=(0, 6))
        self.kit.button(bar, "选择文件", self.pick_file, "file", "slate").pack(side="left")

        device = tk.Frame(self.root, bg=PANEL)
        device.grid(row=1, column=0, sticky="ew")
        controls = tk.Frame(device, bg=PANEL, padx=16, pady=10)
        controls.pack(fill="x")
        tk.Label(controls, text="设备 IP", bg=PANEL, fg=MUTED).pack(side="left")
        self._hosts = load_hosts()
        self.host_var = tk.StringVar(value=self._hosts[0] if self._hosts else DEFAULT_HOST)
        self.host_box = ttk.Combobox(controls, textvariable=self.host_var, values=self._host_values(), width=16)
        self.host_box.pack(side="left", padx=(6, 12), ipady=4)
        self.host_box.bind("<<ComboboxSelected>>", self._save_host)
        self.host_box.bind("<FocusOut>", self._save_host)
        self.host_box.bind("<Return>", self._save_host)
        tk.Label(controls, text="用户", bg=PANEL, fg=MUTED).pack(side="left")
        self.user_var = tk.StringVar(value=DEFAULT_USER)
        self.kit.entry(controls, self.user_var, 10).pack(side="left", padx=(6, 12), ipady=4)
        tk.Label(controls, text="密码", bg=PANEL, fg=MUTED).pack(side="left")
        self.password_var = tk.StringVar(value=DEFAULT_PASSWORD)
        self.kit.entry(controls, self.password_var, 12).pack(side="left", padx=(6, 12), ipady=4)
        self.connect_btn = self.kit.button(controls, "接设备", self.connect_device, "link", "green")
        self.fetch_btn = self.kit.button(controls, "获取日志", self.fetch_device_logs, "download", "teal")
        self.disconnect_btn = self.kit.button(controls, "断开连接", self.disconnect_device, "unlink", "red")
        for button in (self.connect_btn, self.fetch_btn, self.disconnect_btn):
            button.pack(side="left", padx=(0, 6))
        self.disconnect_btn.configure(state="disabled")
        self.link_var = tk.StringVar(value="")
        self.link_label = tk.Label(
            device, textvariable=self.link_var, bg=LINK_BG, fg=GREEN, anchor="w", padx=16, pady=6,
            font=(self.ui_font[0], self.ui_font[1], "bold"),
        )
        tk.Frame(device, bg=LINE, height=1).pack(fill="x", side="bottom")

        notebook = ttk.Notebook(self.root)
        notebook.grid(row=2, column=0, sticky="nsew")
        self.log_page = LogPage(self, notebook, log_path)
        self.blade_page = BladePage(self, notebook)
        self.chassis_page = ChassisPage(self, notebook)
        self.dms_page = DmsPage(self, notebook)
        self.upgrade_page = UpgradePage(self, notebook)
        self.switch_page = SwitchPage(self, notebook)
        self.mac_page = MacPage(self, notebook)
        self.ssh_page = SshPage(self, notebook)

    def accept_dropped(self, paths: list[str]) -> None:
        self.log_page.accept_dropped(paths)

    def pick_dir(self) -> None:
        self.log_page.pick_dir()

    def pick_file(self) -> None:
        self.log_page.pick_file()

    def _host_values(self) -> list[str]:
        values = list(self._hosts)
        if DEFAULT_HOST not in values:
            values.append(DEFAULT_HOST)
        return values

    def _save_host(self, _event=None) -> None:
        text = self.host_var.get().strip()
        try:
            valid_ipv4(text)
        except ValueError:
            return
        self._hosts = remember_host(text)
        self.host_box["values"] = self._host_values()

    def login(self) -> tuple[str, str, str]:
        self._save_host()
        return self.host_var.get().strip(), self.user_var.get().strip() or DEFAULT_USER, self.password_var.get()

    def set_status(self, message: str) -> None:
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
        buttons = (
            self.connect_btn, self.fetch_btn,
            *self.upgrade_page.action_buttons(),
            *self.switch_page.action_buttons(),
            *self.mac_page.action_buttons(),
            *self.dms_page.action_buttons(),
            *self.blade_page.action_buttons(),
            *self.chassis_page.action_buttons(),
        )
        for button in buttons:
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
        self.set_status("已断开连接")

    def connect_device(self) -> None:
        host, user, password = self.login()
        if not host:
            messagebox.showwarning("接设备", "请填写设备 IP")
            return
        self.start_device("connect", host, user, password, f"正在连接 {host}…")

    def fetch_device_logs(self) -> None:
        host, user, password = self.login()
        if not host:
            messagebox.showwarning("获取日志", "请填写设备 IP")
            return
        self.start_device("fetch", host, user, password, f"正在连接 {host}，准备获取日志…")

    def start_device(
        self, kind: str, host: str, user: str, password: str, message: str,
        image: str = "", dms: tuple[str, str] = ("", ""), command: str = "",
        hosts: tuple[str, ...] = (), version: str = "", options: dict | None = None,
    ) -> None:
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
            self._device_dms_ip = ""
            self._device_dms_port = ""
            self._device_report = ""
            self._device_mac = None
        self._set_device_busy(True)
        self.set_status(message)
        if kind == "dms_read":
            self.dms_page.show_pending("正在读取 DMS 配置…")
        threading.Thread(
            target=self._device_worker,
            args=(kind, host, user, password, image, dms, command, hosts, version, options or {}),
            daemon=True,
        ).start()
        self.root.after(200, self._poll_device)

    def _upgrade_many(
        self, hosts: tuple[str, ...], user: str, password: str, image: str, progress, expected: str,
    ) -> str:
        lines: list[str] = []
        failed = False
        total = len(hosts)

        def publish(current: str) -> None:
            report = "\n".join(lines + ([current] if current else []))
            progress(current or (lines[-1] if lines else ""), report)

        for index, host in enumerate(hosts, 1):
            remember_host(host)
            prefix = f"{host}（{index}/{total}）"
            try:
                publish(f"{prefix} 正在记录 DMS 地址…")
                dms_ip, dms_port = read_dms_endpoint(host, user, password)
                previous = ""
                try:
                    previous = read_chassis_version(host, user, password)
                except Exception:
                    previous = ""
                publish(f"{prefix} 已记录 DMS {dms_ip} {dms_port}，正在推送升级包…")
                remote = push_image(
                    host, user, password, image,
                    lambda text, prefix=prefix: publish(f"{prefix} {text}"),
                )
                publish(f"{prefix} 已推送到 {remote}，正在升级并等待重启…")
                start_upgrade(host, user, password, image)
                version = read_version_after_reboot(
                    host, user, password, lambda text: publish(f"{prefix} {text}"), previous,
                )
                if not versions_match(version, expected):
                    raise RuntimeError(f"升级后版本 {version}，与升级包版本 {expected} 不一致")
                publish(f"{prefix} 版本 {version} 与升级包一致，正在写回 DMS {dms_ip} {dms_port}…")
                try:
                    write_dms_endpoint(host, user, password, dms_ip, dms_port)
                except Exception as exc:
                    raise RuntimeError(
                        f"版本 {version} 已与升级包一致，写回 DMS {dms_ip} {dms_port} 失败：{exc}"
                    ) from exc
                lines.append(
                    f"{host} 升级成功，版本 {version}，已写回 DMS {dms_ip} {dms_port}，并执行 systemctl restart chmc"
                )
                publish("")
            except Exception as exc:  # noqa: BLE001 - one device must not stop the rest
                failed = True
                lines.append(f"{host} 失败：{exc}")
                publish("")
        text = "\n".join(lines)
        if failed:
            raise RuntimeError(text)
        return text

    def _device_worker(
        self, kind: str, host: str, user: str, password: str, image: str, dms: tuple[str, str], command: str,
        hosts: tuple[str, ...] = (), expected: str = "", options: dict | None = None,
    ) -> None:
        options = options or {}
        try:
            def progress(text: str, report: str | None = None) -> None:
                with self._device_lock:
                    self._device_message = text
                    if report is not None:
                        self._device_report = report

            dest = ""
            version = ""
            dms_ip = ""
            dms_port = ""
            mac_info = None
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
            elif kind == "upgrade_many":
                text = self._upgrade_many(hosts, user, password, image, progress, expected)
            elif kind == "switch_upgrade":
                text = upgrade_switches(
                    hosts, image, bool(options.get("app")), tuple(options.get("app_files") or ()), command, progress,
                )
            elif kind == "mac_read":
                mac_info = read_lan_mac(host, user, password)
                text = format_read(mac_info)
            elif kind == "mac_write":
                text = burn_lan_mac(
                    host, user, password, str(options.get("eth0") or ""), str(options.get("second") or ""), progress,
                )
            elif kind == "upgrade":
                command = start_upgrade(host, user, password, image)
                text = f"已下发升级：{command}"
            elif kind == "dms_read":
                dms_ip, dms_port = read_dms_endpoint(host, user, password)
                text = f"DMS {dms_ip} {dms_port}"
            elif kind == "dms_write":
                dms_ip, dms_port = write_dms_endpoint(host, user, password, dms[0], dms[1])
                text = f"已下发 DMS {dms_ip} {dms_port}，并重启 chmc"
            elif kind in {"fru_blade_read", "fru_blade_write", "fru_chassis_read", "fru_chassis_write"}:
                text = run_fru_command(host, user, password, command)
            else:
                raise RuntimeError(f"未知操作 {kind}")
            with self._device_lock:
                self._device_state = "ready"
                self._device_message = text
                self._device_dest = dest
                self._device_version = version
                self._device_dms_ip = dms_ip
                self._device_dms_port = dms_port
                self._device_mac = mac_info
                self._device_error = ""
        except Exception as exc:  # noqa: BLE001 - shown in the window
            failed = {
                "connect": "连接失败",
                "fetch": "获取日志失败",
                "push": "推送失败",
                "upgrade": "升级失败",
                "upgrade_many": "升级失败",
                "switch_upgrade": "交换板升级失败",
                "mac_read": "读取 MAC 失败",
                "mac_write": "烧录 MAC 失败",
                "dms_read": "读取 DMS 失败",
                "dms_write": "下发 DMS 失败",
                "fru_blade_read": "读取刀片 FRU 失败",
                "fru_blade_write": "写入刀片 FRU 失败",
                "fru_chassis_read": "读取机框 FRU 失败",
                "fru_chassis_write": "写入机框 FRU 失败",
            }.get(kind, "设备操作失败")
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
            dms_ip = self._device_dms_ip
            dms_port = self._device_dms_port
            report = self._device_report
            mac_info = self._device_mac
        if state == "running":
            self.set_status(message)
            if self._device_kind == "upgrade_many":
                self.upgrade_page.show_status(message)
                if report:
                    self.upgrade_page.show_progress(report)
            elif self._device_kind == "switch_upgrade":
                self.switch_page.show_status(message)
            elif self._device_kind in {"mac_read", "mac_write"}:
                self.mac_page.show_status(message)
            self.root.after(200, self._poll_device)
            return
        self._set_device_busy(False)
        if state == "error":
            if self._device_kind.startswith("fru_chassis"):
                self.chassis_page.show_output(error or message)
            elif self._device_kind.startswith("fru_"):
                self.blade_page.show_output(error or message)
            elif self._device_kind in {"dms_read", "dms_write"}:
                self.dms_page.show_error(error or message)
            elif self._device_kind == "upgrade_many":
                self.upgrade_page.show_output(error or message, ok=False)
            elif self._device_kind == "switch_upgrade":
                self.switch_page.show_output(error or message, ok=False)
            elif self._device_kind in {"mac_read", "mac_write"}:
                self.mac_page.show_error(error or message)
            self.set_status(error or message)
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
            if kind in {"dms_read", "dms_write"} and dms_ip:
                self.dms_page.set_endpoint(dms_ip, dms_port, written=(kind == "dms_write"))
            if kind == "connect":
                self._set_link(host, version)
                self.set_status(message)
            elif kind == "fru_blade_read":
                self.blade_page.show_output(message)
                self.blade_page.apply_fields(message)
                self.set_status(f"已读取槽位 {self.blade_page.blade_slot_var.get().strip()} 的 FRU")
            elif kind == "fru_chassis_read":
                self.chassis_page.show_output(message)
                self.chassis_page.apply_fields(message)
                self.set_status("已读取机框 FRU")
            elif kind == "fru_blade_write":
                self.blade_page.show_output(message)
                self.set_status("刀片 FRU 已下发")
            elif kind == "fru_chassis_write":
                self.chassis_page.show_output(message)
                self.set_status("FRU 已写入")
            elif kind == "dms_write":
                self.set_status(message)
                messagebox.showinfo("下发 DMS", message)
            elif kind == "upgrade_many":
                self.upgrade_page.show_output(message, ok=True)
                self.set_status("升级成功")
                messagebox.showinfo("一起升级", message)
            elif kind == "switch_upgrade":
                self.switch_page.show_output(message, ok=True)
                self.set_status("交换板升级命令已执行")
                messagebox.showinfo("交换板升级", message)
            elif kind == "mac_read" and mac_info:
                self.mac_page.show_read(mac_info, message)
                self.set_status("已读取 MAC")
            elif kind == "mac_write":
                self.mac_page.show_output(message, ok=True)
                self.set_status("MAC 烧录完成，设备正在重启")
                messagebox.showinfo("烧录 MAC", message)
            else:
                self.set_status(message)
            if dest:
                self.log_page.analyze(dest)
