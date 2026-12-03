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
)

MONTHS = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}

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
    months = [e.first[0] for e in edges if e.first]
    span = bool(months) and (max(months) - min(months) > 6)

    def key(edge: FileEdge):
        if not edge.first:
            return (99, 99, "99:99:99", edge.name)
        month, day, hms = edge.first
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
    first_error: dict | None = None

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
                if level in ("W", "E"):
                    issue = {
                        "ts": ts,
                        "level": level,
                        "cat": "issue",
                        "cat_label": "异常",
                        "title": msg.strip()[:180],
                        "target": func,
                        "result": "错误" if level == "E" else "警告",
                        "detail": msg,
                        "func": func,
                        "file": edge.name,
                        "line": lineno,
                        "path": str(edge.path),
                    }
                    analysis.issues.append(issue)
                    sig = _signature(msg)
                    bucket = issue_acc.get(sig)
                    if bucket is None:
                        issue_acc[sig] = {
                            "signature": sig,
                            "count": 1,
                            "level": level,
                            "func": func,
                            "sample": msg.strip()[:220],
                            "ts": ts,
                            "file": edge.name,
                            "line": lineno,
                            "path": str(edge.path),
                            "title": msg.strip()[:180],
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
    if analysis.files:
        started_at = next((f["start"] for f in analysis.files if f["start"]), "")
        ended_at = next((f["end"] for f in reversed(analysis.files) if f["end"]), "")
        analysis.start = started_at
        analysis.end = ended_at
    analysis.brief = _brief(analysis, first_error)
    analysis.elapsed = (datetime.now() - started).total_seconds()
    return analysis


def _brief(analysis: Analysis, first_error: dict | None) -> list[str]:
    s = analysis.stats
    c = analysis.counts
    lines = [
        f"时间 {analysis.start or '—'} 至 {analysis.end or '—'}，"
        f"{len(analysis.files)} 个文件，{analysis.line_count:,} 行"
        f"（无法解析 {analysis.bad:,} 行）。"
    ]
    power = c.get("power", 0)
    if power:
        lines.append(
            f"电源控制下发 {power:,} 次：唤醒 {s.get('power_wakeup', 0):,} 次，"
            f"休眠 {s.get('power_sleep', 0):,} 次。"
            f"FRU 执行 {s.get('fru_run', 0):,} 次，拒绝 {s.get('fru_reject', 0):,} 次，"
            f"跳过 {s.get('fru_skip', 0):,} 次，完成 {s.get('fru_done', 0):,} 次。"
        )
    led = c.get("led", 0)
    if led:
        lines.append(
            f"定位灯控制 {s.get('led_off', 0) + s.get('led_flash', 0) + s.get('led_other', 0):,} 次："
            f"关闭 {s.get('led_off', 0):,}，闪烁 {s.get('led_flash', 0):,}，"
            f"其他动作 {s.get('led_other', 0):,}。"
        )
    if s.get("emu"):
        lines.append(f"编码卡控制下发 {s.get('emu', 0):,} 次。")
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
    if not analysis.events and not analysis.issues:
        lines.append("没有电源控制、定位灯、编码卡、告警、主备切换或异常。")
    if analysis.periodic:
        parts = [f"{name} {count:,}" for name, count in analysis.periodic.items()]
        lines.append("周期日志未逐条展开：" + "，".join(parts) + "。")
    warns = analysis.levels.get("W", 0)
    errors = analysis.levels.get("E", 0)
    if first_error:
        lines.append(
            f"错误 {errors:,} 条。首条 {first_error['ts']} {first_error['file']}:{first_error['line']} "
            f"{first_error['func']}：{first_error['msg']}"
        )
    elif warns:
        lines.append(f"警告 {warns:,} 条，没有错误。")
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
        "alert_group_count": len(analysis.alert_groups),
        "fru_read_group_count": len(analysis.fru_read_groups),
        "issue_group_count": len(analysis.issue_groups),
    }


def self_test() -> None:
    cases = [
        ("handle_ctrl_power", "I", "ctrl power, type: 0, chassis slot: 4, action: wakeup", "机箱槽位 4 唤醒"),
        ("handle_ctrl_locate_led", "I", "ctrl locate led, slot: 1, action: 2", "定位灯闪烁"),
        ("handle_ctrl_locate_led", "I", "ctrl locate led, slot: 3, action: 0", "定位灯关闭"),
        ("handle_encoding_card_ctrl", "I", "encoding_card_ctrl chassis slot: 3 -> real 5, type: 4", "FRU槽位 5"),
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
