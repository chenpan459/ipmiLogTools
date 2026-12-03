"""按钮、输入框和只读文本这些各页共用的控件。"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ui.theme import BLUE, LINE, MUTED, PANEL, SOFT, TEXT, TONES, asset_path


class UiKit:
    def __init__(self, root: tk.Tk, ui_font: tuple) -> None:
        self.root = root
        self.ui_font = ui_font
        self._icons: dict[str, tk.PhotoImage] = {}

    def icon(self, name: str) -> tk.PhotoImage | None:
        if not name:
            return None
        if name not in self._icons:
            path = asset_path(f"icons/{name}.png")
            if not path.is_file():
                return None
            self._icons[name] = tk.PhotoImage(file=str(path))
        return self._icons[name]

    def button(self, parent, text, command, icon: str = "", tone: str = "slate") -> tk.Button:
        bg, fg, active = TONES.get(tone, TONES["slate"])
        image = self.icon(icon)
        options = {}
        if image is not None:
            options["image"] = image
            options["compound"] = "left"
        return tk.Button(
            parent, text=text, command=command, bg=bg, fg=fg, font=self.ui_font,
            activebackground=active, activeforeground=fg, relief="flat", bd=0, padx=12, pady=6,
            highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE, cursor="hand2",
            disabledforeground="#8a97a6", **options,
        )

    def card(self, parent, accent: str = "", pad: tuple[int, int] = (16, 14)) -> tuple[tk.Frame, tk.Frame]:
        outer = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE)
        row = tk.Frame(outer, bg=PANEL)
        row.pack(fill="both", expand=True)
        if accent:
            tk.Frame(row, bg=accent, width=3).pack(side="left", fill="y")
        inner = tk.Frame(row, bg=PANEL, padx=pad[0], pady=pad[1])
        inner.pack(side="left", fill="both", expand=True)
        return outer, inner

    def heading(self, parent, text: str, icon: str = "", fg: str = TEXT, bg: str = PANEL, size: int = 12) -> tk.Label:
        options = {}
        image = self.icon(icon) if icon else None
        if image is not None:
            options["image"] = image
            options["compound"] = "left"
        label = tk.Label(parent, text=text, bg=bg, fg=fg, font=(self.ui_font[0], size, "bold"), **options)
        label.pack(anchor="w")
        return label

    def caption(self, parent, text: str, bg: str = PANEL) -> None:
        tk.Label(parent, text=text, bg=bg, fg=MUTED, anchor="w", justify="left", wraplength=980).pack(anchor="w", pady=(4, 0))

    def entry(
        self, parent, variable: tk.StringVar, width: int | None = None, bg: str = PANEL,
        fg: str = TEXT, readonly: bool = False, bold: bool = False,
    ) -> tk.Entry:
        options: dict = {
            "textvariable": variable, "bg": bg, "fg": fg, "insertbackground": TEXT,
            "relief": "flat", "highlightthickness": 1, "highlightbackground": LINE, "highlightcolor": BLUE,
        }
        if width is not None:
            options["width"] = width
        if readonly:
            options["state"] = "readonly"
            options["readonlybackground"] = bg
        if bold:
            options["font"] = (self.ui_font[0], 11, "bold")
        return tk.Entry(parent, **options)

    def metric(self, parent, value: str, label: str, command, icon: str = "", tone: str = "slate") -> tk.Frame:
        bg, fg, _active = TONES.get(tone, TONES["slate"])
        tile = tk.Frame(parent, bg=bg, highlightthickness=1, highlightbackground=LINE, cursor="hand2")
        inner = tk.Frame(tile, bg=bg, padx=12, pady=8)
        inner.pack(fill="both")
        top = tk.Frame(inner, bg=bg)
        top.pack(anchor="w")
        image = self.icon(icon)
        if image is not None:
            tk.Label(top, image=image, bg=bg).pack(side="left", padx=(0, 6))
        tk.Label(top, text=value, bg=bg, fg=fg, font=(self.ui_font[0], 14, "bold")).pack(side="left")
        tk.Label(inner, text=label, bg=bg, fg=MUTED).pack(anchor="w", pady=(2, 0))

        def fire(_event: tk.Event | None = None) -> None:
            command()

        for widget in (tile, inner, top, *top.winfo_children(), *inner.winfo_children()):
            widget.bind("<Button-1>", fire)
        return tile

    def field(self, parent, label: str, variable: tk.StringVar, width: int, bg: str = PANEL) -> None:
        tk.Label(parent, text=label, bg=bg, fg=MUTED).pack(side="left")
        self.entry(parent, variable, width, PANEL).pack(side="left", padx=(6, 14), ipady=4)

    def choice(self, parent, label: str, variable: tk.StringVar, width: int, values: tuple[str, ...], bg: str = PANEL) -> ttk.Combobox:
        if label:
            tk.Label(parent, text=label, bg=bg, fg=MUTED).pack(side="left")
        box = ttk.Combobox(parent, textvariable=variable, values=values, width=width, state="readonly")
        box.pack(side="left", padx=(6, 14), ipady=2)
        return box

    def fru_result(self, page: tk.Frame, mono: tuple) -> tk.Text:
        outer, output = self.card(page, pad=(16, 12))
        outer.grid(row=1, column=0, sticky="nsew", padx=16, pady=(8, 16))
        output.columnconfigure(0, weight=1)
        output.rowconfigure(1, weight=1)
        tk.Label(output, text="执行结果", bg=PANEL, fg=TEXT, font=(self.ui_font[0], 12, "bold")).grid(row=0, column=0, sticky="w")
        text = tk.Text(
            output, bg=SOFT, fg=TEXT, insertbackground=TEXT, relief="flat",
            wrap="word", font=mono, height=8, padx=8, pady=8, insertwidth=0, cursor="xterm",
            highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE,
        )
        text.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        self.selectable(text)
        return text

    def selectable(self, widget: tk.Text) -> None:
        """允许鼠标选中和复制，不让键盘改掉日志内容。"""
        menu = tk.Menu(widget, tearoff=0)
        menu.add_command(label="复制", command=lambda: self.copy_text(widget))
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

    def copy_text(self, widget: tk.Text) -> None:
        try:
            text = widget.get("sel.first", "sel.last")
        except tk.TclError:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def install_entry_clipboard(self) -> None:
        """所有输入框都支持复制、粘贴、剪切和全选。"""

        def _copy(widget: tk.Entry) -> None:
            try:
                text = widget.selection_get()
            except tk.TclError:
                return
            self.root.clipboard_clear()
            self.root.clipboard_append(text)

        def _paste(widget: tk.Entry) -> None:
            try:
                text = self.root.clipboard_get()
            except tk.TclError:
                return
            try:
                widget.delete("sel.first", "sel.last")
            except tk.TclError:
                pass
            widget.insert("insert", text)

        menu = tk.Menu(self.root, tearoff=0)
        target: dict[str, tk.Entry | None] = {"widget": None}

        def current() -> tk.Entry | None:
            return target["widget"]

        def cut() -> None:
            widget = current()
            if widget is not None:
                _copy(widget)
                try:
                    widget.delete("sel.first", "sel.last")
                except tk.TclError:
                    pass

        def copy() -> None:
            widget = current()
            if widget is not None:
                _copy(widget)

        def paste() -> None:
            widget = current()
            if widget is not None:
                _paste(widget)

        def select_all() -> None:
            widget = current()
            if widget is None:
                return
            widget.select_range(0, "end")
            widget.icursor("end")

        menu.add_command(label="剪切", command=cut)
        menu.add_command(label="复制", command=copy)
        menu.add_command(label="粘贴", command=paste)
        menu.add_separator()
        menu.add_command(label="全选", command=select_all)

        def popup(event: tk.Event) -> str:
            target["widget"] = event.widget
            event.widget.focus_set()
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()
            return "break"

        def on_copy(event: tk.Event) -> str:
            _copy(event.widget)
            return "break"

        def on_cut(event: tk.Event) -> str:
            _copy(event.widget)
            try:
                event.widget.delete("sel.first", "sel.last")
            except tk.TclError:
                pass
            return "break"

        def on_paste(event: tk.Event) -> str:
            _paste(event.widget)
            return "break"

        def on_select_all(event: tk.Event) -> str:
            event.widget.select_range(0, "end")
            event.widget.icursor("end")
            return "break"

        for sequence, handler in (
            ("<Button-3>", popup),
            ("<Control-c>", on_copy),
            ("<Control-C>", on_copy),
            ("<Control-Insert>", on_copy),
            ("<Control-x>", on_cut),
            ("<Control-X>", on_cut),
            ("<Shift-Delete>", on_cut),
            ("<Control-v>", on_paste),
            ("<Control-V>", on_paste),
            ("<Shift-Insert>", on_paste),
            ("<Control-a>", on_select_all),
            ("<Control-A>", on_select_all),
        ):
            self.root.bind_class("Entry", sequence, handler)
