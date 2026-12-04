"""日志分析页：汇总卡片、操作表和日志原文。"""

from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from analyze.ops_analyze import query_rows
from winutil.win_shell import choose_dropped, open_containing_folder, open_external
from ui.jobs import action_text, count_for, read_context
from ui.theme import AMBER, BG, BLUE, HIT, LINE, MUTED, PANEL, PILLS, RED, TEXT

ROW_H = 32
HEAD_H = 34
COLUMN_WIDTH = {
    "操作": 220,
    "代表原文": 420,
    "结论": 360,
    "时间": 168,
    "位置": 160,
    "对象": 200,
    "功耗变化": 150,
    "状态": 140,
    "结果": 148,
}
COLUMN_STRETCH = {"代表原文", "结论", "对象", "位置"}
# 表头用色块标出列，单元格用同色的浅底，相邻列不会混在一起。
COLUMN_COLORS = (
    ("#d6e6f8", "#f4f8fd", "#1d4f91"),
    ("#d7f0e3", "#f3faf6", "#0b6a3c"),
    ("#ffe8c4", "#fff8ee", "#8a5600"),
    ("#e4dcf6", "#f7f4fc", "#5b458f"),
    ("#d4eeea", "#f2faf8", "#0f6b62"),
    ("#f8d9d4", "#fdf6f5", "#b42318"),
    ("#e3eaf1", "#f6f8fb", "#3d4d60"),
    ("#d9e0f6", "#f4f6fc", "#2c3e78"),
)
LEVEL_FG = {"E": RED, "W": AMBER, "I": BLUE, "D": MUTED}


class LogPage:
    def __init__(self, app, notebook: ttk.Notebook, log_path: Path | None) -> None:
        self.app = app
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
        self.tree: tk.Misc | None = None
        self._table: dict | None = None
        self._cell_font: tkfont.Font | None = None
        self._head_font: tkfont.Font | None = None
        self.frame = tk.Frame(notebook, bg=BG)
        notebook.add(self.frame, text="日志分析", image=app.kit.icon("log"), compound="left")
        log_page = self.frame
        log_page.columnconfigure(0, weight=1)
        log_page.rowconfigure(2, weight=1)

        self.cards = tk.Frame(log_page, bg=BG)
        self.cards.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 8))
        self.pills = tk.Frame(log_page, bg=BG)
        self.pills.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 8))

        body = tk.PanedWindow(log_page, orient=tk.HORIZONTAL, bg=BG, sashwidth=4, sashrelief="flat")
        body.grid(row=2, column=0, sticky="nsew")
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

        tools = tk.Frame(left, bg=BG)
        tools.pack(fill="x", padx=8, pady=(4, 8))
        self.pager_var = tk.StringVar(value="")
        self.app.kit.button(tools, "下一页", self.next_page, "next").pack(side="right", padx=(6, 0))
        self.app.kit.button(tools, "上一页", self.prev_page, "prev").pack(side="right", padx=6)
        tk.Label(tools, textvariable=self.pager_var, bg=BG, fg=MUTED).pack(side="right", padx=6)
        self.query_var = tk.StringVar()
        self.query_var.trace_add("write", self._on_search)
        self.app.kit.entry(tools, self.query_var, 18).pack(side="left", padx=(0, 8), ipady=3)
        self.file_var = tk.StringVar(value="全部文件")
        self.file_box = ttk.Combobox(tools, textvariable=self.file_var, state="readonly", width=12)
        self.file_box["values"] = ("全部文件",)
        self.file_box.pack(side="left", padx=4)
        self.file_box.bind("<<ComboboxSelected>>", lambda _e: self.reload(reset=True))
        self.order_var = tk.StringVar(value="从早到晚")
        order = ttk.Combobox(tools, textvariable=self.order_var, state="readonly", width=10, values=("从早到晚", "从晚到早"))
        order.pack(side="left", padx=4)
        order.bind("<<ComboboxSelected>>", lambda _e: self.reload(reset=True))
        self.detail_btn = self.app.kit.button(tools, "展开明细", self.toggle_detail, "list")

        self.table_frame = tk.Frame(left, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        self.table_frame.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        log_head = tk.Frame(right, bg=PANEL, padx=12, pady=10)
        log_head.pack(fill="x")
        self.earlier_btn = self.app.kit.button(log_head, "更早", lambda: self.extend_log(-200, 0), "up")
        self.later_btn = self.app.kit.button(log_head, "更晚", lambda: self.extend_log(0, 200), "down")
        self.jump_btn = self.app.kit.button(log_head, "定位", self.jump_hit, "pin", "blue")
        self.open_btn = self.app.kit.button(log_head, "系统打开", self.system_open, "external")
        self.folder_btn = self.app.kit.button(log_head, "打开目录", self.open_folder, "folder", "blue")
        for button in (self.open_btn, self.folder_btn, self.jump_btn, self.later_btn, self.earlier_btn):
            button.pack(side="right", padx=(6, 0))
        titles = tk.Frame(log_head, bg=PANEL)
        titles.pack(side="left", fill="x", expand=True)
        self.log_title = tk.StringVar(value="日志原文")
        self.log_path_var = tk.StringVar(value="点击左侧一条分析结果，打开对应日志并定位到那一行。")
        tk.Label(titles, textvariable=self.log_title, bg=PANEL, fg=TEXT, anchor="w", font=(self.app.ui_font[0], 11, "bold")).pack(fill="x")
        tk.Label(titles, textvariable=self.log_path_var, bg=PANEL, fg=MUTED, anchor="w").pack(fill="x")
        self._set_log_buttons(False)

        find_bar = tk.Frame(right, bg=PANEL)
        find_bar.pack(fill="x", padx=12, pady=(0, 8))
        tk.Label(find_bar, text="关键字", bg=PANEL, fg=MUTED).pack(side="left")
        self.log_find_var = tk.StringVar()
        self._log_find_job: str | None = None
        self.log_find_var.trace_add("write", self._on_log_find)
        self.app.kit.entry(find_bar, self.log_find_var).pack(side="left", fill="x", expand=True, padx=(8, 0), ipady=3)

        log_wrap = tk.Frame(right, bg=PANEL)
        log_wrap.pack(fill="both", expand=True)
        self.log = tk.Text(
            log_wrap, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
            wrap="none", font=self.app.mono, padx=8, pady=6, insertwidth=0, cursor="xterm",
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
        self.app.kit.selectable(self.log)

        brief = tk.Frame(log_page, bg=BG)
        brief.grid(row=3, column=0, sticky="ew", padx=16)
        self.app.kit.button(brief, "分析说明", self.toggle_brief, "info", "blue").pack(side="left", pady=8)
        self.brief = tk.Text(
            brief, height=7, bg=PANEL, fg=TEXT, relief="flat", wrap="word", font=self.app.ui_font,
            highlightthickness=1, highlightbackground=LINE, padx=8, pady=6,
        )
        self.brief.configure(state="disabled")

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
        self.app.set_status("正在分析…")
        self.app.path_var.set(path)
        self._clear_tree()
        self.app.engine.start(path)
        self.app.root.after(200, self._poll)

    def _poll(self) -> None:
        state, message, error, _analysis = self.app.engine.snapshot()
        if state == "running":
            self.app.set_status(message)
            self.app.root.after(200, self._poll)
            return
        if state == "error":
            self.app.set_status(error or "分析失败")
            messagebox.showerror("分析失败", error or "分析失败")
            return
        if state == "ready":
            _state, _message, _error, analysis = self.app.engine.snapshot()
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
                "issue_group_count": len(analysis.issue_groups),
                "warn_group_count": sum(1 for group in analysis.issue_groups if group["level"] != "E"),
                "error_group_count": sum(1 for group in analysis.issue_groups if group["level"] == "E"),
                "alert_group_count": len(analysis.alert_groups),
                "fru_read_group_count": len(analysis.fru_read_groups),
                "power_group_count": len(analysis.power_groups),
                "power_fail_count": sum(1 for g in analysis.power_groups if g.get("failed")),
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
        self.app.path_var.set(f"{mode}  {shown}  {summary.get('start') or '—'} 至 {summary.get('end') or '—'}")
        self.app.set_status(f"{summary.get('file_count', 0)} 个文件 · {summary.get('line_count', 0):,} 行 · {summary.get('elapsed', 0)} 秒")
        for child in self.cards.winfo_children():
            child.destroy()
        stats = summary.get("stats") or {}
        cards = [
            ("power", "电源控制", summary.get("counts", {}).get("power", 0)),
            ("led", "定位灯", stats.get("led_off", 0) + stats.get("led_flash", 0) + stats.get("led_other", 0)),
            ("emu", "编码卡", stats.get("emu", 0)),
            ("fru_read", "FRU读取", summary.get("fru_read_group_count") or 0),
            ("blade_power", "开机未到S0" if summary.get("power_fail_count") else "刀片电源",
             summary.get("power_fail_count") or summary.get("power_group_count") or 0),
            ("alert", "告警", summary.get("alert_group_count") or 0),
            ("issue", "警告", summary.get("warn_group_count") or 0),
            ("issue", "错误", summary.get("error_group_count") or 0),
        ]
        card_look = {
            "电源控制": ("power", "amber"),
            "定位灯": ("led", "blue"),
            "编码卡": ("emu", "violet"),
            "FRU读取": ("fruread", "green"),
            "刀片电源": ("power", "amber"),
            "开机未到S0": ("power", "red"),
            "告警": ("alert", "red"),
            "警告": ("warn", "amber"),
            "错误": ("error", "red"),
        }
        for cat, label, value in cards:
            icon, tone = card_look.get(label, ("", "slate"))
            self.app.kit.metric(self.cards, f"{value:,}", label, lambda c=cat: self.set_cat(c), icon, tone).pack(side="left", padx=(0, 8))
        for child in self.pills.winfo_children():
            child.destroy()
        for cat, label in PILLS:
            button = self.app.kit.button(self.pills, f"{label} {count_for(cat, summary):,}", lambda c=cat: self.set_cat(c))
            if cat == self.cat:
                button.configure(bg="#e8f1fb", fg=BLUE, highlightbackground=BLUE, highlightcolor=BLUE)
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
        self.group = cat in ("alert", "issue", "fru_read", "blade_power")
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
            self.app.root.after_cancel(self._search_job)
        self._search_job = self.app.root.after(250, lambda: self.reload(reset=True))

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
        _state, _message, _error, analysis = self.app.engine.snapshot()
        if analysis is None:
            return
        if self.cat in ("alert", "issue", "fru_read", "blade_power"):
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
        if self.group and self.cat == "blade_power":
            rows = self._filter_groups(analysis.power_groups)
            self.total = len(rows)
            self.pager_var.set(f"{len(rows):,} 个槽位")
            self._show_rows(
                ("槽位", "状态", "功耗变化", "结论", "时间", "位置"),
                [
                    (row["target"], row.get("state") or "", row.get("power") or "",
                     row.get("conclusion") or "", row.get("ts") or "", f"{row['file']}:{row['line']}")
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
                (row["ts"], row["level"], action_text(row.get("title") or "", row.get("target") or ""), row.get("target") or "",
                 row.get("result") or "", f"{row['file']}:{row['line']}")
                for row in data["rows"]
            ],
            data["rows"],
        )
        if not data["rows"] and self.summary and not self.summary.get("event_count"):
            self.app.set_status("没有抽出控制、告警或状态变化。周期日志写在分析说明里。")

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
        for child in self.table_frame.winfo_children():
            child.destroy()
        self.tree = None
        self._table = None
        self.row_by_iid.clear()

    def _show_rows(self, columns: tuple[str, ...], values: list[tuple], rows: list[dict]) -> None:
        self._clear_tree()
        if self._cell_font is None:
            self._cell_font = tkfont.Font(font=self.app.ui_font)
            self._head_font = tkfont.Font(font=(self.app.ui_font[0], self.app.ui_font[1], "bold"))
        head = tk.Canvas(self.table_frame, bg=PANEL, height=HEAD_H, highlightthickness=0, bd=0)
        body = tk.Canvas(self.table_frame, bg=PANEL, highlightthickness=0, bd=0)
        ybar = ttk.Scrollbar(self.table_frame, orient="vertical", command=body.yview)
        xbar = ttk.Scrollbar(self.table_frame, orient="horizontal")

        def scroll_x(*args) -> None:
            head.xview(*args)
            body.xview(*args)

        def on_x(*args) -> None:
            xbar.set(*args)
            head.xview_moveto(args[0])

        xbar.configure(command=scroll_x)
        body.configure(yscrollcommand=ybar.set, xscrollcommand=on_x)
        head.grid(row=0, column=0, sticky="ew")
        body.grid(row=1, column=0, sticky="nsew")
        ybar.grid(row=1, column=1, sticky="ns")
        xbar.grid(row=2, column=0, sticky="ew")
        self.table_frame.rowconfigure(1, weight=1)
        self.table_frame.columnconfigure(0, weight=1)
        self.tree = body
        self._table = {
            "columns": columns,
            "values": values,
            "rows": rows,
            "selected": None,
            "widths": [],
            "pref": [COLUMN_WIDTH.get(name, 72) for name in columns],
            "sized": set(),
            "drag": None,
            "head": head,
            "body": body,
        }
        for index, row in enumerate(rows):
            self.row_by_iid[str(index)] = row
        body.bind("<Configure>", self._layout_table)
        body.bind("<Button-1>", self._click_table)
        body.bind("<B1-Motion>", self._drag_column)
        body.bind("<ButtonRelease-1>", self._end_drag)
        body.bind("<Motion>", self._hover_edge)
        body.bind("<MouseWheel>", self._wheel_table)
        body.bind("<Button-4>", self._wheel_table)
        body.bind("<Button-5>", self._wheel_table)
        head.bind("<Button-1>", self._press_head)
        head.bind("<B1-Motion>", self._drag_column)
        head.bind("<ButtonRelease-1>", self._end_drag)
        head.bind("<Motion>", self._hover_edge)
        self._layout_table()

    def _layout_table(self, _event=None) -> None:
        table = self._table
        if not table:
            return
        width = table["body"].winfo_width()
        if width <= 1:
            return
        columns = table["columns"]
        bases = list(table["pref"])
        widths = list(bases)
        extra = width - sum(bases)
        stretch = [
            index for index, name in enumerate(columns)
            if name in COLUMN_STRETCH and index not in table["sized"]
        ]
        if extra > 0 and stretch:
            share, remain = divmod(extra, len(stretch))
            for offset, index in enumerate(stretch):
                widths[index] += share + (1 if offset < remain else 0)
        if widths == table["widths"]:
            return
        table["widths"] = widths
        self._paint_table()

    def _paint_table(self) -> None:
        table = self._table
        if not table or not table["widths"]:
            return
        columns = table["columns"]
        widths = table["widths"]
        total_w = sum(widths)
        head = table["head"]
        body = table["body"]
        x0, y0 = body.xview()[0], body.yview()[0]
        head.delete("all")
        body.delete("all")
        x = 0
        for index, name in enumerate(columns):
            header, _cell, fg = COLUMN_COLORS[index % len(COLUMN_COLORS)]
            column_w = widths[index]
            head.create_rectangle(x, 0, x + column_w, HEAD_H, fill=header, outline="")
            head.create_text(
                x + column_w / 2, HEAD_H / 2, text=name, fill=fg, font=self._head_font, anchor="center",
            )
            x += column_w
        for row_index, value in enumerate(table["values"]):
            level = str(table["rows"][row_index].get("level") or "")
            text_fg = LEVEL_FG.get(level, TEXT)
            y = row_index * ROW_H
            x = 0
            picked = table["selected"] == row_index
            for index, cell in enumerate(value):
                header, cell_bg, _fg = COLUMN_COLORS[index % len(COLUMN_COLORS)]
                column_w = widths[index]
                body.create_rectangle(x, y, x + column_w, y + ROW_H, fill=header if picked else cell_bg, outline="")
                shown = self._fit_cell(str(cell), column_w - 16)
                body.create_text(
                    x + column_w / 2, y + ROW_H / 2, text=shown, fill=text_fg,
                    font=self._cell_font, anchor="center",
                )
                x += column_w
        head.configure(scrollregion=(0, 0, total_w, HEAD_H))
        body.configure(scrollregion=(0, 0, total_w, max(len(table["values"]) * ROW_H, 1)))
        body.xview_moveto(x0)
        body.yview_moveto(y0)
        head.xview_moveto(x0)

    def _fit_cell(self, text: str, width: int) -> str:
        font = self._cell_font
        if font is None or width <= 12 or font.measure(text) <= width:
            return text
        ellipsis = "…"
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if font.measure(text[:mid] + ellipsis) <= width:
                lo = mid
            else:
                hi = mid - 1
        return (text[:lo] + ellipsis) if lo else ellipsis

    def _edge_index(self, canvas_x: float) -> int | None:
        table = self._table
        if not table or not table["widths"]:
            return None
        acc = 0.0
        best = None
        best_dist = 6.0
        for index, column_w in enumerate(table["widths"]):
            acc += column_w
            dist = abs(canvas_x - acc)
            if dist <= best_dist:
                best = index
                best_dist = dist
        return best

    def _hover_edge(self, event) -> None:
        table = self._table
        if not table:
            return
        canvas = event.widget
        edge = self._edge_index(canvas.canvasx(event.x))
        canvas.configure(cursor="sb_h_double_arrow" if edge is not None or table.get("drag") else "")

    def _press_head(self, event) -> None:
        table = self._table
        if not table:
            return
        x = table["head"].canvasx(event.x)
        edge = self._edge_index(x)
        if edge is not None:
            self._begin_drag(edge, x)

    def _begin_drag(self, index: int, canvas_x: float) -> None:
        table = self._table
        if not table:
            return
        table["drag"] = {"index": index, "x": canvas_x, "width": table["pref"][index]}
        table["sized"].add(index)

    def _drag_column(self, event) -> None:
        table = self._table
        if not table or not table.get("drag"):
            return
        drag = table["drag"]
        x = event.widget.canvasx(event.x)
        table["pref"][drag["index"]] = max(56, int(drag["width"] + x - drag["x"]))
        self._layout_table()

    def _end_drag(self, _event=None) -> None:
        if self._table:
            self._table["drag"] = None

    def _click_table(self, event) -> None:
        table = self._table
        if not table:
            return
        x = table["body"].canvasx(event.x)
        edge = self._edge_index(x)
        if edge is not None:
            self._begin_drag(edge, x)
            return
        y = table["body"].canvasy(event.y)
        index = int(y // ROW_H)
        if index < 0 or index >= len(table["rows"]):
            return
        table["selected"] = index
        self._paint_table()
        row = table["rows"][index]
        self.show_log(row["path"], int(row["line"]), row.get("file") or "")

    def _wheel_table(self, event) -> None:
        table = self._table
        if not table:
            return
        if getattr(event, "num", None) == 4:
            table["body"].yview_scroll(-3, "units")
        elif getattr(event, "num", None) == 5:
            table["body"].yview_scroll(3, "units")
        else:
            table["body"].yview_scroll(int(-event.delta / 120) or (-1 if event.delta > 0 else 1), "units")

    def show_log(self, path: str, line: int, file_name: str) -> None:
        _state, _message, _error, analysis = self.app.engine.snapshot()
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
        _state, _message, _error, analysis = self.app.engine.snapshot()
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
            self.app.root.after_cancel(self._log_find_job)
        self._log_find_job = self.app.root.after(120, self._highlight_log)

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
