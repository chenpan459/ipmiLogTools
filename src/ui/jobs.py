"""后台分析日志，并按行号取出原文。"""

from __future__ import annotations

import threading
from pathlib import Path

from analyze.ops_analyze import KEY_CATS, STATE_CATS, Analysis, analyze


def action_text(title: str, target: str) -> str:
    """操作列只留动作。槽位已经在对象列，不再重复。"""
    text = title.strip()
    slot = target.strip()
    if slot and slot in text:
        text = text.replace(slot, "", 1)
        text = text.replace("：，", "：").replace("： ", "：")
        text = " ".join(text.split()).strip(" ：:，,")
    return text or title


def count_for(cat: str, summary: dict) -> int:
    counts = summary.get("counts") or {}
    if cat == "key":
        return sum(counts.get(name, 0) for name in KEY_CATS)
    if cat == "state":
        return sum(counts.get(name, 0) for name in STATE_CATS)
    if cat == "issue":
        return summary.get("issue_group_count") or 0
    if cat == "alert":
        return summary.get("alert_group_count") or 0
    if cat == "fru_read":
        return summary.get("fru_read_group_count") or 0
    if cat == "blade_power":
        return summary.get("power_group_count") or 0
    return counts.get(cat, 0)


def read_context(analysis: Analysis, raw_path: str, line: int, start: int, end: int) -> dict:
    path = str(Path(raw_path).expanduser().resolve())
    if path not in analysis.allowed:
        raise PermissionError("只能打开本次分析过的日志文件")
    meta = next((item for item in analysis.files if item["path"] == path), None)
    total = meta["lines"] if meta else 0
    if line < 1:
        line = 1
    if start <= 0 and end <= 0:
        start = max(1, line - 80)
        end = line + 80
    start = max(1, start)
    end = max(start, end)
    if end - start > 2000:
        end = start + 2000
    rows = []
    more_after = False
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for number, text in enumerate(handle, 1):
            if number < start:
                continue
            if number > end:
                more_after = True
                total = max(total, number)
                break
            rows.append({"n": number, "text": text.rstrip("\n")})
            total = max(total, number)
    return {
        "path": path,
        "file": Path(path).name,
        "line": line,
        "start": start,
        "end": rows[-1]["n"] if rows else start,
        "total": total,
        "more_before": start > 1,
        "more_after": more_after or (total > 0 and (rows[-1]["n"] if rows else start) < total),
        "rows": rows,
    }


class Analyzer:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.state = "idle"
        self.message = ""
        self.error = ""
        self.job = 0
        self.analysis: Analysis | None = None

    def start(self, raw_path: str) -> None:
        path = str(Path(raw_path).expanduser())
        with self.lock:
            self.job += 1
            job = self.job
            self.state = "running"
            self.message = "正在分析…"
            self.error = ""
        threading.Thread(target=self._run, args=(path, job), daemon=True).start()

    def _run(self, path: str, job: int) -> None:
        try:
            def progress(text: str) -> None:
                with self.lock:
                    if self.job == job:
                        self.message = text

            progress(f"正在分析 {path}")
            result = analyze(path, progress=progress)
            with self.lock:
                if self.job != job:
                    return
                self.analysis = result
                self.state = "ready"
                self.message = f"分析完成，用时 {result.elapsed:.1f} 秒"
                self.error = ""
        except Exception as exc:  # noqa: BLE001 - shown in the window
            with self.lock:
                if self.job != job:
                    return
                self.state = "error"
                self.error = str(exc)
                self.message = "分析失败"

    def snapshot(self) -> tuple[str, str, str, Analysis | None]:
        with self.lock:
            return self.state, self.message, self.error, self.analysis
