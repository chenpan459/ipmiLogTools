"""读取 CHMC 日志文件，按时间排序并汇总操作。

一行是哪种操作，由 log_classify 判断。周期调试只计数，不逐条列出。
机箱槽位和 FRU 槽位按日志原文分开。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from analyze.log_classify import (
    CAT_LABEL,
    CHASSIS_DMS_MAP,
    KEY_CATS,
    PERIODIC,
    SIG_HEX,
    SIG_NUM,
    STATE_CATS,
    classify,
    state_name,
)

MONTHS = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}

RX_IPMI_TX = re.compile(r"ipmba ipmi tx: slot=(\d+)")
RX_IPMI_RSP_FAIL = re.compile(r"rsp parse failed rc=(-?\d+)")

LINE_RE = re.compile(
    r"^([A-Z][a-z]{2})\s+(\d{1,2})\s+(\d{2}:\d{2}:\d{2})\s+"
    r"\S+:\s+([A-Z]):\s+([A-Za-z_][A-Za-z0-9_]*):\s+(\d+)\s+\|\s+(.*)$"
)
TS_RE = re.compile(r"^([A-Z][a-z]{2})\s+(\d{1,2})\s+(\d{2}:\d{2}:\d{2})\b")


@dataclass
class FileEdge:
    path: Path
    name: str
    size: int
    first: tuple[int, int, str] | None = None
    last: tuple[int, int, str] | None = None
    lines: int = 0
    bad: int = 0
    start: str = ""
    end: str = ""


@dataclass
class Analysis:
    mode: str
    root: str
    files: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)
    line_count: int = 0
    bad: int = 0
    skipped: list[str] = field(default_factory=list)
    start: str = ""
    end: str = ""
    counts: dict = field(default_factory=dict)
    stats: dict = field(default_factory=dict)
    brief: list[str] = field(default_factory=list)
    alert_groups: list[dict] = field(default_factory=list)
    fru_read_groups: list[dict] = field(default_factory=list)
    issue_groups: list[dict] = field(default_factory=list)
    elapsed: float = 0.0
    allowed: set[str] = field(default_factory=set)
    levels: dict = field(default_factory=dict)
    periodic: dict = field(default_factory=dict)
    power_groups: list[dict] = field(default_factory=list)


class YearClock:
    def __init__(self, base_year: int):
        self.year = base_year
        self.prev: int | None = None

    def feed(self, month: int, day: int, hms: str) -> str:
        if self.prev is not None and month < self.prev:
            self.year += 1
        self.prev = month
        return f"{self.year:04d}-{month:02d}-{day:02d} {hms}"


def _parse_ts(line: str) -> tuple[int, int, str] | None:
    m = TS_RE.match(line)
    if not m:
        return None
    mon, day, hms = m.groups()
    month = MONTHS.get(mon)
    if not month:
        return None
    return month, int(day), hms


def _edge_ts(path: Path) -> tuple[tuple[int, int, str] | None, tuple[int, int, str] | None]:
    first = None
    last = None
    with path.open("rb") as fh:
        while True:
            raw = fh.readline()
            if not raw:
                break
            ts = _parse_ts(raw.decode("utf-8", "replace"))
            if ts:
                first = ts
                break
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - 16384))
        tail = fh.read().decode("utf-8", "replace").splitlines()
        for line in reversed(tail):
            ts = _parse_ts(line)
            if ts:
                last = ts
                break
    return first, last


def _is_binary(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return b"\0" in fh.read(4096)
    except OSError:
        return True


def collect_inputs(path: Path) -> tuple[str, str, list[Path]]:
    path = path.expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"路径不存在：{path}")
    if path.is_file():
        return "file", str(path.parent), [path]
    if path.is_dir():
        files = [p for p in path.iterdir() if p.is_file() and not p.name.startswith(".")]
        files.sort(key=lambda p: p.name)
        return "dir", str(path), files
    raise FileNotFoundError(f"不是文件或目录：{path}")


def _chrono_sort(edges: list[FileEdge]) -> list[FileEdge]:
    """按每个文件结束时间从早到晚排。

    轮转文件首尾相接。用开头时间会把「一月写到十二月」的最旧文件排到十二月之后，
    因为跨年时 1 月会被当成下一年。结束时间仍按跨年处理：同时出现 12 月和 1 月，
    且相差超过半年时，1 月到 6 月算下一年。
    """
    marks = [(edge.last or edge.first) for edge in edges if (edge.last or edge.first)]
    months = [mark[0] for mark in marks]
    span = bool(months) and (max(months) - min(months) > 6)

    def key(edge: FileEdge):
        ts = edge.last or edge.first
        if not ts:
            return (99, 99, "99:99:99", edge.name)
        month, day, hms = ts
        if span and month <= 6:
            month += 12
        return (month, day, hms, edge.name)

    return sorted(edges, key=key)


def _last_date(base_year: int, edges: list[FileEdge]) -> date | None:
    clock = YearClock(base_year)
    last = None
    for edge in edges:
        for ts in (edge.first, edge.last):
            if not ts:
                continue
            text = clock.feed(ts[0], ts[1], ts[2])
            last = datetime.strptime(text, "%Y-%m-%d %H:%M:%S").date()
    return last


def pick_base_year(edges: list[FileEdge], today: date | None = None) -> int:
    today = today or date.today()
    best: tuple[date, int] | None = None
    for base in (today.year, today.year - 1, today.year - 2):
        last = _last_date(base, edges)
        if last is None:
            return today.year
        if last <= today and (best is None or last > best[0]):
            best = (last, base)
    return best[1] if best else today.year


def _signature(msg: str) -> str:
    text = SIG_HEX.sub("H", msg.strip())
    return SIG_NUM.sub("N", text)


def _ipmi_rsp_failure(func: str, msg: str, last_slot: int | None) -> tuple[str, str, str] | None:
    """响应行没有槽位，槽位用最近一次 IPMI 下发。"""
    if func != "smbus_ipmba_ipmi_recv_rsp":
        return None
    failed = RX_IPMI_RSP_FAIL.search(msg)
    if not failed:
        return None
    rc = failed.group(1)
    if last_slot is None:
        return (f"IPMI 响应解析失败 rc={rc}", "槽位未知", f"ipmi-rsp-fail:?:{rc}")
    return (
        f"FRU槽位 {last_slot} IPMI 响应解析失败 rc={rc}",
        f"FRU槽位 {last_slot}",
        f"ipmi-rsp-fail:{last_slot}:{rc}",
    )


def _counts_as_issue(func: str, msg: str) -> bool:
    """重复的开机等待和状态码名称不另算异常，避免把同一次等待加成很大的数字。"""
    if func == "brd_power_state_cmp" and "ignore new state" in msg:
        return False
    if func == "pwr_state_str" and msg.startswith("unknown state"):
        return False
    if func == "pwr_ctrl_check" and "timeout" in msg:
        return False
    return True


def analyze(path: str | Path, today: date | None = None, progress=None) -> Analysis:
    started = datetime.now()
    mode, root, paths = collect_inputs(Path(path))
    edges: list[FileEdge] = []
    skipped: list[str] = []
    for item in paths:
        if _is_binary(item):
            skipped.append(item.name)
            continue
        edge = FileEdge(path=item, name=item.name, size=item.stat().st_size)
        edge.first, edge.last = _edge_ts(item)
        edges.append(edge)
    edges = _chrono_sort(edges)
    base_year = pick_base_year(edges, today)
    clock = YearClock(base_year)

    analysis = Analysis(mode=mode, root=root, skipped=skipped)
    dms_to_phy: dict[int, int] = {}
    phy_to_dms: dict[int, int] = {}
    counts: Counter[str] = Counter()
    stats: Counter[str] = Counter()
    levels: Counter[str] = Counter()
    periodic: Counter[str] = Counter()
    alert_acc: dict[tuple[str, str], dict] = {}
    fru_read_acc: dict[str, dict] = {}
    issue_acc: dict[str, dict] = {}
    power_acc: dict[int, dict] = {}
    first_error: dict | None = None
    last_ipmi_slot: int | None = None

    total_files = len(edges)
    for index, edge in enumerate(edges, 1):
        if progress:
            progress(f"正在读取 {edge.name}（{index}/{total_files}）")
        analysis.allowed.add(str(edge.path))
        with edge.path.open("r", encoding="utf-8", errors="replace") as fh:
            for lineno, line in enumerate(fh, 1):
                edge.lines += 1
                matched = LINE_RE.match(line.rstrip("\n"))
                if not matched:
                    edge.bad += 1
                    analysis.bad += 1
                    continue
                mon, day, hms, level, func, _src, msg = matched.groups()
                month = MONTHS.get(mon)
                if not month:
                    edge.bad += 1
                    analysis.bad += 1
                    continue
                ts = clock.feed(month, int(day), hms)
                if not edge.start:
                    edge.start = ts
                edge.end = ts
                levels[level] += 1
                if func in PERIODIC:
                    periodic[func] += 1
                if func == "mcu_msg_send":
                    sent = RX_IPMI_TX.search(msg)
                    if sent:
                        last_ipmi_slot = int(sent.group(1))
                if level == "E" and first_error is None:
                    first_error = {
                        "ts": ts, "file": edge.name, "line": lineno,
                        "path": str(edge.path), "msg": msg, "func": func,
                    }
                for spec in classify(func, level, msg):
                    extra = spec.get("extra") or {}
                    if spec.get("stat") == "chassis":
                        pairs = CHASSIS_DMS_MAP.get(str(extra.get("model") or "")) or ()
                        dms_to_phy = {src: dst for src, dst in pairs}
                        phy_to_dms = {dst: src for src, dst in pairs}
                    elif dms_to_phy:
                        spec["title"] = _with_dms_slot(spec["title"], dms_to_phy, phy_to_dms)
                        spec["target"] = _with_dms_slot(spec["target"], dms_to_phy, phy_to_dms)
                    _absorb_power(power_acc, spec, ts, level, edge.name, lineno, str(edge.path), func, analysis.events, counts)
                    if not spec.get("listed", True):
                        if spec.get("stat"):
                            stats[spec["stat"]] += 1
                        continue
                    event = {
                        "ts": ts,
                        "level": level,
                        "cat": spec["cat"],
                        "cat_label": CAT_LABEL.get(spec["cat"], spec["cat"]),
                        "title": spec["title"],
                        "target": spec["target"],
                        "result": spec["result"],
                        "detail": msg,
                        "func": func,
                        "file": edge.name,
                        "line": lineno,
                        "path": str(edge.path),
                    }
                    analysis.events.append(event)
                    counts[spec["cat"]] += 1
                    if spec.get("stat"):
                        stats[spec["stat"]] += 1
                    if spec["cat"] == "alert":
                        key = (spec["target"], str(extra.get("alert_id", "")))
                        group = alert_acc.get(key)
                        action = spec["result"]
                        if group is None:
                            group = {
                                "target": spec["target"],
                                "alert_id": str(extra.get("alert_id", "")),
                                "raise": 0,
                                "clear": 0,
                                "last_val": extra.get("value", ""),
                                "last_action": action,
                                "ts": ts,
                                "file": edge.name,
                                "line": lineno,
                                "path": str(edge.path),
                                "func": func,
                                "title": spec["title"],
                            }
                            alert_acc[key] = group
                        if action == "触发":
                            group["raise"] += 1
                        elif action == "清除":
                            group["clear"] += 1
                        group["last_val"] = extra.get("value", "")
                        group["last_action"] = action
                        group["ts"] = ts
                        group["file"] = edge.name
                        group["line"] = lineno
                        group["path"] = str(edge.path)
                        group["title"] = spec["title"]
                    if spec["cat"] == "fru_read":
                        key = spec["target"]
                        group = fru_read_acc.get(key)
                        if group is None:
                            group = {
                                "target": spec["target"],
                                "fail": 0,
                                "ok": 0,
                                "reason": "",
                                "last_action": "",
                                "ts": ts,
                                "file": edge.name,
                                "line": lineno,
                                "path": str(edge.path),
                                "func": func,
                                "title": spec["title"],
                            }
                            fru_read_acc[key] = group
                        if extra.get("outcome") == "ok":
                            group["ok"] += 1
                        else:
                            group["fail"] += 1
                        group["reason"] = extra.get("reason") or spec["result"]
                        group["last_action"] = spec["result"]
                        group["ts"] = ts
                        group["file"] = edge.name
                        group["line"] = lineno
                        group["path"] = str(edge.path)
                        group["func"] = func
                        group["title"] = spec["title"]
                if level in ("W", "E") and _counts_as_issue(func, msg):
                    located = _ipmi_rsp_failure(func, msg, last_ipmi_slot)
                    title = located[0] if located else msg.strip()[:180]
                    target = located[1] if located else func
                    issue = {
                        "ts": ts,
                        "level": level,
                        "cat": "issue",
                        "cat_label": "异常",
                        "title": title,
                        "target": target,
                        "result": "错误" if level == "E" else "警告",
                        "detail": msg,
                        "func": func,
                        "file": edge.name,
                        "line": lineno,
                        "path": str(edge.path),
                    }
                    analysis.issues.append(issue)
                    sig = located[2] if located else _signature(msg)
                    bucket = issue_acc.get(sig)
                    if bucket is None:
                        issue_acc[sig] = {
                            "signature": sig,
                            "count": 1,
                            "level": level,
                            "func": func,
                            "sample": title,
                            "ts": ts,
                            "file": edge.name,
                            "line": lineno,
                            "path": str(edge.path),
                            "title": title,
                        }
                    else:
                        bucket["count"] += 1
                        if level == "E":
                            bucket["level"] = "E"

        analysis.files.append({
            "name": edge.name,
            "path": str(edge.path),
            "size": edge.size,
            "lines": edge.lines,
            "bad": edge.bad,
            "start": edge.start,
            "end": edge.end,
        })
        analysis.line_count += edge.lines

    analysis.counts = dict(counts)
    analysis.counts["issue"] = len(analysis.issues)
    analysis.stats = dict(stats)
    analysis.levels = dict(levels)
    analysis.periodic = {PERIODIC[key]: periodic[key] for key in PERIODIC if periodic.get(key)}
    analysis.alert_groups = sorted(
        alert_acc.values(),
        key=lambda g: (g["raise"] + g["clear"], g["target"]),
        reverse=True,
    )
    analysis.fru_read_groups = sorted(fru_read_acc.values(), key=lambda g: _slot_num(g["target"]))
    analysis.issue_groups = sorted(issue_acc.values(), key=lambda g: (g["level"] != "E", -g["count"]))
    analysis.power_groups = _power_groups(power_acc)
    if analysis.files:
        started_at = next((f["start"] for f in analysis.files if f["start"]), "")
        ended_at = next((f["end"] for f in reversed(analysis.files) if f["end"]), "")
        analysis.start = started_at
        analysis.end = ended_at
    analysis.brief = _brief(analysis, first_error)
    analysis.elapsed = (datetime.now() - started).total_seconds()
    return analysis


def _watts(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.1f}W"


def _power_track(acc: dict[int, dict], slot: int) -> dict:
    track = acc.get(slot)
    if track is None:
        track = {
            "slot": slot,
            "code": "",
            "word": "",
            "last_w": None,
            "emit_w": None,
            "emit_code": "",
            "min_w": None,
            "max_w": None,
            "samples": 0,
            "episode_lo": None,
            "episode_hi": None,
            "accepted": False,
            "booting": False,
            "held": "",
            "failed": False,
            "told": False,
            "ts": "",
            "file": "",
            "line": 0,
            "path": "",
            "func": "",
            "anchor": None,
        }
        acc[slot] = track
    return track


def _place(track: dict, ts: str, file_name: str, lineno: int, path: str, func: str) -> None:
    track["ts"] = ts
    track["file"] = file_name
    track["line"] = lineno
    track["path"] = path
    track["func"] = func


def _emit_power(
    events: list[dict], counts: Counter[str], ts: str, level: str,
    file_name: str, lineno: int, path: str, func: str,
    title: str, target: str, result: str, detail: str,
) -> None:
    events.append({
        "ts": ts,
        "level": level,
        "cat": "blade_power",
        "cat_label": CAT_LABEL.get("blade_power", "刀片电源"),
        "title": title,
        "target": target,
        "result": result,
        "detail": detail,
        "func": func,
        "file": file_name,
        "line": lineno,
        "path": path,
    })
    counts["blade_power"] += 1


def _note_watts(track: dict, watts: float, booting: bool) -> None:
    track["last_w"] = watts
    track["samples"] += 1
    track["min_w"] = watts if track["min_w"] is None else min(track["min_w"], watts)
    track["max_w"] = watts if track["max_w"] is None else max(track["max_w"], watts)
    if booting or track["booting"]:
        if track["episode_lo"] is None:
            track["episode_lo"] = watts
        track["episode_hi"] = watts if track["episode_hi"] is None else max(track["episode_hi"], watts)


def _absorb_power(
    acc: dict[int, dict], spec: dict, ts: str, level: str,
    file_name: str, lineno: int, path: str, func: str,
    events: list[dict], counts: Counter[str],
) -> None:
    extra = spec.get("extra") or {}
    slot = extra.get("slot")
    if not isinstance(slot, int):
        return
    phase = extra.get("phase")
    track = _power_track(acc, slot)
    _place(track, ts, file_name, lineno, path, func)
    target = f"FRU槽位 {slot}"
    action = str(extra.get("action") or "")
    if phase == "accept" and action in {"on", "wakeup"}:
        track["accepted"] = True
        track["booting"] = True
        track["failed"] = False
        track["told"] = False
        if track["last_w"] is not None:
            track["episode_lo"] = track["last_w"]
            track["episode_hi"] = track["last_w"]
        return
    if phase == "state":
        code = str(extra.get("code") or "")
        word = str(extra.get("word") or "")
        track["code"] = code
        track["word"] = word
        if word == "booting" or code == "10":
            track["booting"] = True
            if track["last_w"] is not None and track["episode_lo"] is None:
                track["episode_lo"] = track["last_w"]
                track["episode_hi"] = track["last_w"]
        elif word == "on" or code == "0":
            track["booting"] = False
            track["failed"] = False
            track["held"] = ""
        elif word in {"off", "sleep", "hibernate"} or code == "5":
            track["booting"] = False
        return
    if phase == "hold":
        held = str(extra.get("code") or "")
        track["held"] = held
        track["code"] = held
        track["word"] = str(extra.get("word") or track["word"])
        track["booting"] = True
        return
    if phase == "sample":
        watts = float(extra["watts"])
        code = str(extra.get("code") or "")
        prev = track["emit_code"]
        booting = track["booting"] or code in {"6", "7", "10"}
        _note_watts(track, watts, booting)
        changed = track["emit_w"] is None or prev != code or (
            booting and abs(watts - float(track["emit_w"])) >= 20
        )
        if changed:
            label = state_name(code, track["word"])
            if track["emit_w"] is None:
                title = f"{target} 功耗 {_watts(watts)}（{label}）"
            else:
                title = f"{target} 功耗 {_watts(track['emit_w'])} → {_watts(watts)}（{label}）"
            _emit_power(events, counts, ts, "I", file_name, lineno, path, func, title, target, _watts(watts), spec.get("title") or title)
            track["emit_w"] = watts
            track["emit_code"] = code
        if code:
            track["code"] = code
        return
    if phase in {"failed after retry", "boot failed"} and action in {"on", "wakeup"} and not track["told"]:
        track["failed"] = True
        track["booting"] = False
        track["told"] = True
        track["anchor"] = {"ts": ts, "file": file_name, "line": lineno, "path": path, "func": func}
        lo = track["episode_lo"] if track["episode_lo"] is not None else track["min_w"]
        hi = track["episode_hi"] if track["episode_hi"] is not None else track["max_w"]
        held = state_name(track["held"] or track["code"] or "6", "booting")
        title = f"{target} 开机已接受，停在 {held}，功耗 {_watts(lo)} → {_watts(hi)}，未进入 S0"
        _emit_power(events, counts, ts, "W", file_name, lineno, path, func, title, target, "未进入 S0", title)


def _power_groups(acc: dict[int, dict]) -> list[dict]:
    groups = []
    for slot in sorted(acc):
        track = acc[slot]
        if track["samples"] == 0 and not track["code"] and not track["accepted"]:
            continue
        code = track["held"] if track["failed"] and track["held"] else track["code"]
        word = "booting" if track["failed"] and track["held"] else track["word"]
        state = state_name(code, word) if code else (power_cn(word) if word else "未知")
        if track["min_w"] is not None and track["max_w"] is not None and abs(track["max_w"] - track["min_w"]) >= 5:
            power = f"{_watts(track['min_w'])} → {_watts(track['max_w'])}"
        else:
            power = _watts(track["last_w"])
        if track["failed"]:
            lo = track["episode_lo"] if track["episode_lo"] is not None else track["min_w"]
            hi = track["episode_hi"] if track["episode_hi"] is not None else track["max_w"]
            power = f"{_watts(lo)} → {_watts(hi)}"
            conclusion = f"开机已接受，停在 {state}，功耗 {power}，未进入 S0"
            level = "W"
        elif code == "0" or word == "on":
            conclusion = f"已开机，功耗 {power}"
            level = "I"
        elif code == "5" or word == "off":
            conclusion = f"下电，功耗 {power}"
            level = "I"
        else:
            conclusion = f"{state}，功耗 {power}"
            level = "I"
        place = track["anchor"] or track
        groups.append({
            "target": f"FRU槽位 {slot}",
            "state": state,
            "power": power,
            "conclusion": conclusion,
            "failed": track["failed"],
            "level": level,
            "ts": place.get("ts") or track["ts"],
            "file": place.get("file") or track["file"],
            "line": place.get("line") or track["line"],
            "path": place.get("path") or track["path"],
            "func": place.get("func") or track["func"],
            "title": conclusion,
        })
    return groups


def _brief(analysis: Analysis, first_error: dict | None) -> list[str]:
    s = analysis.stats
    c = analysis.counts
    lines = [
        f"时间 {analysis.start or '—'} 至 {analysis.end or '—'}，"
        f"{len(analysis.files)} 个文件，{analysis.line_count:,} 行"
        f"（无法解析 {analysis.bad:,} 行）。"
    ]
    if c.get("power"):
        issued = s.get("power_wakeup", 0) + s.get("power_sleep", 0) + s.get("power_other", 0)
        bits = []
        if issued:
            named = []
            if s.get("power_wakeup"):
                named.append(f"唤醒 {s['power_wakeup']:,}")
            if s.get("power_sleep"):
                named.append(f"休眠 {s['power_sleep']:,}")
            if s.get("power_other"):
                named.append(f"其他 {s['power_other']:,}")
            detail = "：" + "，".join(named) if named else ""
            bits.append(f"下发 {issued:,} 次{detail}")
        queried = s.get("power_query", 0) + s.get("power_requery", 0)
        if queried:
            bits.append(f"查询电源状态 {queried:,} 次")
        if s.get("power_rsp"):
            bits.append(f"查询响应 {s.get('power_rsp', 0):,} 次")
        if s.get("fru_timeout"):
            bits.append(f"超时 {s.get('fru_timeout', 0):,} 次")
        if s.get("fru_done"):
            bits.append(f"完成 {s.get('fru_done', 0):,} 次")
        failed = s.get("fru_fail", 0) + s.get("fru_boot_fail", 0)
        if failed:
            bits.append(f"失败 {failed:,} 次")
        if s.get("power_report"):
            bits.append(f"向 DMS 上报电源状态 {s.get('power_report', 0):,} 次")
        if bits:
            lines.append("电源控制：" + "，".join(bits) + "。")
    if s.get("fru_run") or s.get("fru_reject") or s.get("fru_skip"):
        lines.append(
            f"FRU 执行 {s.get('fru_run', 0):,} 次，拒绝 {s.get('fru_reject', 0):,} 次，"
            f"跳过 {s.get('fru_skip', 0):,} 次。"
        )
    led = c.get("led", 0)
    if led:
        lines.append(
            f"定位灯控制 {s.get('led_off', 0) + s.get('led_flash', 0) + s.get('led_other', 0):,} 次："
            f"关闭 {s.get('led_off', 0):,}，闪烁 {s.get('led_flash', 0):,}，"
            f"其他动作 {s.get('led_other', 0):,}。"
        )
    if s.get("emu"):
        lines.append(f"编码卡设置工作模式 {s.get('emu', 0):,} 次。")
    chassis = []
    for event in analysis.events:
        if event.get("cat") == "process" and str(event.get("title", "")).startswith("识别机箱"):
            if event["title"] not in chassis:
                chassis.append(event["title"])
    if chassis:
        lines.append("机箱：" + "；".join(chassis) + "。")
    if analysis.fru_read_groups:
        bits = [
            f"{g['target']} 失败 {g['fail']:,} 次、读成 {g['ok']:,} 次"
            for g in analysis.fru_read_groups
        ]
        lines.append("FRU 读取按槽位汇总：" + "；".join(bits) + "。")
    stuck = [g for g in analysis.power_groups if g.get("failed")]
    if stuck:
        lines.append("刀片电源：" + "；".join(f"{g['target']} {g['conclusion']}" for g in stuck) + "。")
    elif analysis.power_groups:
        lines.append(f"刀片电源已按 {len(analysis.power_groups)} 个槽位汇总状态和功耗。")
    if analysis.alert_groups or c.get("threshold"):
        parts = []
        if analysis.alert_groups:
            parts.append(
                f"告警 {len(analysis.alert_groups):,} 组"
                f"（同一对象、同一告警号算一组；"
                f"上报触发 {s.get('alert_raise', 0):,} 次、清除 {s.get('alert_clear', 0):,} 次，"
                f"板卡功耗告警 {s.get('pwr_alert_raise', 0) + s.get('pwr_alert_clear', 0):,} 次）"
            )
        if c.get("threshold"):
            parts.append(f"阈值设置 {c.get('threshold', 0):,} 次")
        lines.append("，".join(parts) + "。")
    link_bits = []
    if s.get("as_change"):
        link_bits.append(f"主备状态变化 {s['as_change']:,} 次")
    if s.get("restart"):
        link_bits.append(f"进程重启 {s['restart']:,} 次")
    if s.get("disc"):
        link_bits.append(f"DMS 断开 {s['disc']:,} 次")
    if s.get("reconn"):
        link_bits.append(f"断开后计划重连 {s['reconn']:,} 次")
    if s.get("egress_stop"):
        link_bits.append(f"断开后停止上报通道 {s['egress_stop']:,} 次")
    if s.get("mpu_lost"):
        link_bits.append(f"主用失联 {s['mpu_lost']:,} 次")
    if s.get("conn"):
        link_bits.append(f"建连 {s['conn']:,} 次")
    if c.get("power_state"):
        link_bits.append(f"电源状态变化 {c['power_state']:,} 次")
    if c.get("present"):
        link_bits.append(f"在位变化 {c['present']:,} 次")
    if link_bits:
        lines.append("，".join(link_bits) + "。")
    if s.get("dms_ep"):
        lines.append(f"IP下发：向刀片下发 DMS 地址 {s['dms_ep']:,} 次。")
    mac_bits = []
    if s.get("td_mac_send"):
        mac_bits.append(f"下发 {s['td_mac_send']:,} 次")
    if s.get("td_mac_t"):
        mac_bits.append(f"交换T板确认 {s['td_mac_t']:,} 次")
    if s.get("td_mac_d"):
        mac_bits.append(f"交换D板确认 {s['td_mac_d']:,} 次")
    if s.get("td_mac_fail"):
        mac_bits.append(f"未确认 {s['td_mac_fail']:,} 次")
    if mac_bits:
        lines.append("下发T/D MAC：" + "，".join(mac_bits) + "。")
    if s.get("ver_report") or s.get("ver_ack") or s.get("ver_fail"):
        ver_bits = []
        if s.get("ver_report"):
            ver_bits.append(f"上报 {s['ver_report']:,} 次")
        if s.get("ver_ack"):
            ver_bits.append(f"DMS 确认 {s['ver_ack']:,} 次")
        if s.get("ver_fail"):
            ver_bits.append(f"DMS 未确认 {s['ver_fail']:,} 次")
        lines.append("版本上报：" + "，".join(ver_bits) + "。")
    if not analysis.events and not analysis.issues:
        lines.append("没有电源控制、定位灯、编码卡、告警、主备切换或异常。")
    if analysis.periodic:
        parts = [f"{name} {count:,}" for name, count in analysis.periodic.items()]
        lines.append("周期日志未逐条展开：" + "，".join(parts) + "。")
    kinds = len(analysis.issue_groups)
    errors = sum(1 for group in analysis.issue_groups if group["level"] == "E")
    if kinds:
        lines.append(f"异常 {kinds} 种，其中错误 {errors} 种。相同内容合并成一种。")
    elif first_error:
        lines.append(
            f"首条错误 {first_error['ts']} {first_error['file']}:{first_error['line']} "
            f"{first_error['func']}：{first_error['msg']}"
        )
    lines.append("机箱槽位和 FRU 槽位按日志原文分开显示。")
    if analysis.skipped:
        lines.append("已跳过疑似二进制文件：" + "、".join(analysis.skipped))
    return lines


def _with_dms_slot(text: str, dms_to_phy: dict[int, int], phy_to_dms: dict[int, int]) -> str:
    """6U4 上，命令里的机箱槽位是 DMS 槽位，slot# 是机箱物理槽位。"""
    if not text or not dms_to_phy:
        return text

    def command_slot(match: re.Match) -> str:
        number = int(match.group(1))
        physical = dms_to_phy.get(number)
        if physical is None:
            return match.group(0)
        return f"DMS{number}→机箱{physical}"

    def fru_slot(match: re.Match) -> str:
        number = int(match.group(1))
        dms = phy_to_dms.get(number)
        if dms is None:
            return match.group(0)
        return f"FRU{number}←DMS{dms}"

    text = re.sub(r"机箱槽位 (\d+)", command_slot, text)
    text = re.sub(r"FRU槽位 (\d+)", fru_slot, text)
    text = re.sub(r"DMS(\d+)→机箱(\d+) → FRU\2←DMS\1", r"DMS\1→机箱\2", text)
    return re.sub(r"DMS(\d+)→机箱(\d+) / FRU\2←DMS\1", r"DMS\1→机箱\2", text)


def _slot_num(target: str) -> int:
    match = re.search(r"(\d+)", target or "")
    return int(match.group(1)) if match else 0


def _match_q(row: dict, q: str) -> bool:
    if not q:
        return True
    blob = " ".join(
        str(row.get(k, "")) for k in ("ts", "title", "target", "result", "detail", "func", "file", "cat_label")
    ).lower()
    return q in blob


def query_rows(analysis: Analysis, cat: str, q: str, file_name: str, order: str, offset: int, limit: int) -> dict:
    if cat == "issue":
        source = analysis.issues
    elif cat == "key":
        source = [e for e in analysis.events if e["cat"] in KEY_CATS]
    elif cat == "state":
        source = [e for e in analysis.events if e["cat"] in STATE_CATS]
    elif cat == "all":
        source = analysis.events
    else:
        source = [e for e in analysis.events if e["cat"] == cat]
    if file_name:
        source = [e for e in source if e["file"] == file_name]
    needle = q.strip().lower()
    if needle:
        source = [e for e in source if _match_q(e, needle)]
    if order == "desc":
        source = list(reversed(source))
    total = len(source)
    offset = max(0, offset)
    limit = min(max(1, limit), 500)
    rows = source[offset:offset + limit]
    return {"total": total, "offset": offset, "limit": limit, "rows": rows}


def summary_dict(analysis: Analysis) -> dict:
    return {
        "mode": analysis.mode,
        "root": analysis.root,
        "line_count": analysis.line_count,
        "bad": analysis.bad,
        "start": analysis.start,
        "end": analysis.end,
        "file_count": len(analysis.files),
        "counts": analysis.counts,
        "stats": analysis.stats,
        "levels": analysis.levels,
        "brief": analysis.brief,
        "files": analysis.files,
        "skipped": analysis.skipped,
        "elapsed": round(analysis.elapsed, 2),
        "periodic": analysis.periodic,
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


def self_test() -> None:
    cases = [
        ("handle_ctrl_power", "I", "ctrl power, type: 0, chassis slot: 4, action: wakeup", "机箱槽位 4 唤醒"),
        ("handle_ctrl_locate_led", "I", "ctrl locate led, slot: 1, action: 2", "定位灯闪烁"),
        ("handle_ctrl_locate_led", "I", "ctrl locate led, slot: 3, action: 0", "定位灯关闭"),
        ("handle_encoding_card_ctrl", "I", "encoding_card_ctrl chassis slot: 3 -> real 5, type: 4", "设置工作模式 4"),
        ("brd_fru_ctrl", "W", "slot#1 (S6) fru ctrl <bc wakeup> rejected: 1102ms since last <bc wakeup> (min 5000)", "被拒绝"),
        ("bmc_fru_cache", "E", "slot#8 (S255) Unknown header version 0x0f", "FRU槽位 8 读取失败"),
        ("bmc_fru_read", "D", "slot#8 (S255) request: offs=0, cnt=8", None),
        ("bmc_fru_read_failed", "W", "dm-fru#8 read failed, retry in 3000ms", None),
        ("brd_fru_poll", "W", "slot#7 (S255) fru read timeout", "FRU槽位 7 读取超时"),
        ("brd_fru_decode", "E", "slot#7 (S1) FRU product area parse failed", "产品区解析失败"),
        ("brd_fru_print", "I", "slot#7 (S255) FRU size: 80", "FRU槽位 7 读取完成"),
        ("brd_fru_print", "I", " product: BC-I3-13100-M128-D2T-B", None),
        ("brd_fru_ctrl", "I", "slot#3 (S10) already at <bc wakeup> target (S10), skip fru ctrl", "跳过"),
        ("brd_power_state_change", "I", "slot#7 (S0) power state -> on", "上电"),
        ("brd_power_state_cmp", "W", "slot#8 (S6) booting, ignore new state: 6", "查询响应：停在 S6"),
        ("bmc_cmd_get_power_state", "I", "slot#8 (S6) tx source=power_state_poll netfn=0x04 cmd=0x2d sensor=0", "查询电源状态"),
        ("brd_power_state_refresh_query", "I", "slot#8 (S6) query power state (ctrl fail)", "重新查询电源状态"),
        ("ws_send", "D", 'json msg: {"reqmsg":"report_brd_power_status","reqid":"a","reqdata":{"slot":5,"bc_power":"off"}}', "向 DMS 上报电源状态：下电"),
        ("handle_ws_rx_msg", "D", 'json msg: {"resid":"a","resmsg":"report_brd_power_status","resdata":{"result":0,"slot":5}}', "DMS 确认"),
        ("brd_power_state_query_done", "I", "slot#8 (S6) report power state after query: unknown", "查询响应：未知"),
        ("brd_pwr_usage_on_reply", "D", "slot#8 (S6) brd power: V=12.2 I=5.0 P=60.6 (netfn=0x3a len=6)", "60.6W"),
        ("pwr_ctrl_check", "I", "slot#3 (S0) <bc wakeup> done", "FRU槽位 3 唤醒完成"),
        ("pwr_ctrl_check", "W", "slot#3 (S10) <bc on> timeout, query power state: retry 6", "FRU槽位 3 上电超时，第 6 次查询电源"),
        ("pwr_ctrl_check", "W", "slot#3 (S10) <bc on> failed after retry", "FRU槽位 3 上电重试后失败"),
        ("pwr_ctrl_check", "W", "slot#3 (S5) <bc on> boot failed", "FRU槽位 3 上电启动失败"),
        ("pwr_ctrl_check", "I", "slot#1 (S11) <all reset> done", "FRU槽位 1 全部复位完成"),
        ("dm_send_alert", "I", "dm-fan#3 send alert id=3002 val=5780 clear=0", "触发"),
        ("dm_send_alert", "I", "dm-fan#3 send alert id=3002 val=0 clear=1", "清除"),
        ("wsc_rsp_cb", "W", "dms server disconnected, reason: 75, ws state: f, do clean", "reason 75"),
        ("ws_schedule_reconnect", "W", "dms server disconnected, retry in 5s", "5 秒后重连"),
        ("dm_egress_batch", "I", "dm report: stopped, 29 items", "停止上报（29 条）"),
        ("dm_egress_batch", "I", "dm alert: stopped, 31 items", "停止告警（31 条）"),
        ("dm_egress_batch", "I", "dm audit: stopped, 2 items", "停止审计（2 条）"),
        ("dm_egress_batch", "I", "dm audit: full trigger, 1 items", None),
        ("bmc_dms_ep_send", "I", "slot#1 (S255) notify bmc dms wss://172.21.67.200:443", "下发 DMS 172.21.67.200:443"),
        ("handle_set_dms_ep_reply", "D", "slot#1 (S255) set dms endpoint reply ok", "DMS 地址设置已应答"),
        ("sw_slot_notify_on_fru_ready", "I", "switch slot: chassis FRU ready, notify switches (slot + MAC)", "机框 FRU 就绪"),
        ("sw_switch_send_slot_once", "I", "switch slot: sent slot=1 mac1=ba:b9:11:18:b8:01 mac2=26:14:11:18:e4:01", "MAC1 ba:b9:11:18:b8:01、MAC2 26:14:11:18:e4:01"),
        ("sw_switch_slot_on_rsp", "I", "switch slot: SW-T acked, stop slot notify", "交换T板已确认"),
        ("sw_switch_slot_on_rsp", "I", "switch slot: SW-D acked, stop slot notify", "交换D板已确认"),
        (
            "ws_send", "D",
            'json msg: {"reqmsg":"report_chassis_version","reqid":"90ba4cf21c52e2","reqdata":{"dev_id":"80d314c37119d429","mpu_app":"1.2.17","mpu_sdk":"1.2.17","switch_sdk_t":"0.0.0.11","switch_app_t":"0.0.0.33","switch_swm_t":"0.0.0.9","switch_sdk_d":"0.0.0.11","switch_app_d":"0.0.0.33","switch_swm_d":"0.0.0.9"}}',
            "MPU应用 1.2.17",
        ),
        (
            "handle_ws_rx_msg", "D",
            'json msg: {"resid":"90ba4cf21c52e2","resmsg":"report_chassis_version","resdata":{"result":0}}',
            "DMS 确认机框版本",
        ),
        ("wsc_rsp_cb", "I", "CLIENT_ESTABLISHED", "已连接"),
        ("as_state_change", "I", "as -> STANDBY, cause: dms lost, restart chmc process", "备用"),
        ("handle_as_switch", "I", "recv AS_SWITCH rsp, agree to: 0", None),
        ("psu_process_udev_event", "I", "PSU[0] driver unbind, trigger reinit", "解绑"),
        ("chassis_slot_init", "I", "chassis type 6U4 (CBC-HDC06041), dms slots 1-4", "1→1、2→3、3→5、4→7"),
        ("chassis_slot_init", "I", "chassis type 5U8 (CBC-HDC05081), dms slots 1-8", "DMS 槽位 1-8"),
    ]
    for func, level, msg, expect in cases:
        specs = classify(func, level, msg)
        if expect is None:
            if specs:
                raise AssertionError(f"expected no op for {msg!r}, got {specs}")
            continue
        if not specs or expect not in specs[0]["title"]:
            raise AssertionError(f"{msg!r} -> {specs!r}, missing {expect!r}")
