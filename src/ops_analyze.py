"""Parse CHMC syslog files and extract operations worth reading.

Periodic debug (bandwidth, version replies, sync acks) is counted but not
listed. Chassis slot and FRU slot# are kept as written in the log.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

MONTHS = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}

LINE_RE = re.compile(
    r"^([A-Z][a-z]{2})\s+(\d{1,2})\s+(\d{2}:\d{2}:\d{2})\s+"
    r"\S+:\s+([A-Z]):\s+([A-Za-z_][A-Za-z0-9_]*):\s+(\d+)\s+\|\s+(.*)$"
)
TS_RE = re.compile(r"^([A-Z][a-z]{2})\s+(\d{1,2})\s+(\d{2}:\d{2}:\d{2})\b")

POWER_WORD = {
    "wakeup": "唤醒",
    "sleep": "休眠",
    "on": "上电",
    "off": "下电",
    "booting": "启动中",
    "unknown": "未知",
    "reset": "复位",
}
LED_WORD = {"0": "关闭", "2": "闪烁", "off": "关闭", "on": "常亮", "flash": "闪烁"}
AS_WORD = {"ACTIVE": "主用", "STANDBY": "备用", "active": "主用", "standby": "备用"}
CAUSE_WORD = {
    "dms lost, restart chmc process": "DMS 丢失，并重启进程",
    "peer active, restart chmc process": "对端成为主用，并重启进程",
    "peer died": "对端失效",
    "preferred": "本侧优先",
}

CAT_LABEL = {
    "power": "电源控制",
    "led": "定位灯",
    "emu": "编码卡",
    "fru": "FRU执行",
    "power_state": "电源状态",
    "present": "在位",
    "as": "主备",
    "link": "DMS链路",
    "process": "进程",
    "psu": "电源模块",
    "threshold": "告警阈值",
    "alert": "告警",
    "issue": "异常",
}

KEY_CATS = ("power", "led", "emu", "fru", "as", "link", "process", "psu", "threshold")
STATE_CATS = ("power_state", "present")
PERIODIC = {
    "sw_bandwidth_update": "带宽更新",
    "handle_get_version_rsp": "版本应答",
    "handle_as_sync_req": "数据同步",
    "handle_report_app_status": "应用状态上报",
    "sw_slot_push": "交换槽位通知",
    "sw_msg_send_by_type": "交换命令发送",
    "dm_report_period_cb": "周期上报",
    "ws_send": "WebSocket 发送",
    "handle_ws_rx_msg": "WebSocket 接收",
}

RX_POWER = re.compile(r"type:\s*(\S+),\s*chassis slot:\s*(\d+),\s*action:\s*(\w+)")
RX_LED = re.compile(r"slot:\s*(\d+),\s*action:\s*(\w+)")
RX_EMU = re.compile(r"chassis slot:\s*(\d+)\s*->\s*real\s*(\d+),\s*type:\s*(\d+)")
RX_FRU = re.compile(r"fru ctrl,\s*slot#(\d+)\s+\(S(\d+)\)\s*->\s*bc\s+(\w+)")
RX_FRU_SKIP = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+already at <bc\s+(\w+)>")
RX_FRU_REJ = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+fru ctrl <bc\s+(\w+)>\s+rejected:\s*(\d+)ms")
RX_FRU_OK = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+accepted:\s*bc\s+(\w+)")
RX_FRU_DONE = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+<bc\s+(\w+)>\s+done")
RX_STATE = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+power state\s+->\s+(\w+)")
RX_PRESENT = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+(present|absent)")
RX_ALERT = re.compile(r"(\S+)\s+send alert id=(\d+)\s+val=(\S+)\s+clear=(\d+)")
RX_PWR_ALERT = re.compile(
    r"slot#(\d+)\s+\(S(\d+)\)\s+brd power alert id=(\d+)\s+delta=(\S+)\s+clear=(\d+)"
)
RX_TH = re.compile(r"(\S+)\s+set alert\s+(\S+)\s+threshold:\s*(\S+)")
RX_AS = re.compile(r"as\s+->\s+(\w+),\s*cause:\s*(.*)$")
RX_AS_REQ = re.compile(r"AS SW req:\s*(\w+),\s*switch to\s+(\w+)")
RX_REASON = re.compile(r"reason:\s*(\d+)")
RX_RETRY = re.compile(r"retry in\s*(\d+)s")
RX_EGRESS_STOP = re.compile(r"dm\s+(\w+):\s+stopped,\s*(\d+)\s+items")
RX_PSU = re.compile(r"PSU\[(\d+)\]\s+driver\s+(bind|unbind)")
RX_CHASSIS = re.compile(r"chassis type\s+(\S+)\s+\(([^)]+)\)")
RX_LED_REPLY = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+set fru led state reply\s+(\w+)")
RX_EMU_REPLY = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+encoding card ctrl reply\s+(\w+)")
SIG_HEX = re.compile(r"0x[0-9a-fA-F]+")
SIG_NUM = re.compile(r"\d+")


def power_cn(word: str) -> str:
    return POWER_WORD.get(word, word)


def classify(func: str, level: str, msg: str) -> list[dict]:
    """Return zero or more operation records for one log line."""
    if func == "handle_ctrl_power":
        m = RX_POWER.search(msg)
        if not m:
            return [_raw("power", msg, "", "已下发")]
        _typ, slot, action = m.groups()
        stat = {"wakeup": "power_wakeup", "sleep": "power_sleep"}.get(action, "power_other")
        return [_op(
            "power",
            f"机箱槽位 {slot} {power_cn(action)}",
            f"机箱槽位 {slot}",
            "已下发",
            stat,
        )]

    if func == "handle_ctrl_locate_led":
        m = RX_LED.search(msg)
        if not m:
            return [_raw("led", msg, "", "已下发")]
        slot, action = m.groups()
        name = LED_WORD.get(action)
        stat = {"0": "led_off", "off": "led_off", "2": "led_flash", "flash": "led_flash"}.get(action, "led_other")
        title = f"机箱槽位 {slot} 定位灯{name}" if name else f"机箱槽位 {slot} 定位灯动作 {action}"
        return [_op("led", title, f"机箱槽位 {slot}", "已下发", stat)]

    if func == "handle_encoding_card_ctrl":
        m = RX_EMU.search(msg)
        if not m:
            return [_raw("emu", msg, "", "已下发")]
        chassis, real, typ = m.groups()
        return [_op(
            "emu",
            f"编码卡控制：机箱槽位 {chassis} → FRU槽位 {real}，类型 {typ}",
            f"机箱槽位 {chassis} / FRU槽位 {real}",
            "已下发",
            "emu",
        )]

    if func == "brd_fru_ctrl":
        m = RX_FRU_REJ.search(msg)
        if m:
            slot, _s, action, gap = m.groups()
            return [_op(
                "fru",
                f"FRU槽位 {slot} {power_cn(action)}被拒绝（距上次 {gap} ms）",
                f"FRU槽位 {slot}",
                "已拒绝",
                "fru_reject",
            )]
        m = RX_FRU_SKIP.search(msg)
        if m:
            slot, _s, action = m.groups()
            return [_op(
                "fru",
                f"FRU槽位 {slot} 已在{power_cn(action)}目标，跳过",
                f"FRU槽位 {slot}",
                "已跳过",
                "fru_skip",
            )]
        m = RX_FRU.search(msg)
        if m:
            slot, _s, action = m.groups()
            return [_op(
                "fru",
                f"FRU槽位 {slot} 执行{power_cn(action)}",
                f"FRU槽位 {slot}",
                "已执行",
                "fru_run",
            )]
        return [_raw("fru", msg, "", "")]

    if func == "brd_fru_ctrl_reply":
        m = RX_FRU_OK.search(msg)
        if not m:
            return [_raw("fru", msg, "", "已接受")]
        slot, _s, action = m.groups()
        return [_op("fru", f"FRU槽位 {slot} 接受{power_cn(action)}", f"FRU槽位 {slot}", "已接受", "fru_accept")]

    if func == "pwr_ctrl_check":
        m = RX_FRU_DONE.search(msg)
        if not m:
            return [_raw("fru", msg, "", "已完成")]
        slot, _s, action = m.groups()
        return [_op("fru", f"FRU槽位 {slot} {power_cn(action)}完成", f"FRU槽位 {slot}", "已完成", "fru_done")]

    if func == "handle_set_fru_led_state_reply":
        m = RX_LED_REPLY.search(msg)
        if not m:
            return [_raw("led", msg, "", "已应答")]
        slot, _s, how = m.groups()
        result = "已应答" if how == "ok" else how
        return [_op("led", f"FRU槽位 {slot} 定位灯设置{result}", f"FRU槽位 {slot}", result, "led_reply")]

    if func == "handle_encoding_card_ctrl_reply":
        m = RX_EMU_REPLY.search(msg)
        if not m:
            return [_raw("emu", msg, "", "已应答")]
        slot, _s, how = m.groups()
        result = "已应答" if how == "ok" else how
        return [_op("emu", f"FRU槽位 {slot} 编码卡控制{result}", f"FRU槽位 {slot}", result, "emu_reply")]

    if func == "brd_power_state_change":
        m = RX_STATE.search(msg)
        if not m:
            return [_raw("power_state", msg, "", "")]
        slot, code, state = m.groups()
        return [_op(
            "power_state",
            f"FRU槽位 {slot} 电源变为{power_cn(state)}",
            f"FRU槽位 {slot} · S{code}",
            power_cn(state),
            f"state_{state}",
        )]

    if func == "slot_present_set":
        m = RX_PRESENT.search(msg)
        if not m:
            return [_raw("present", msg, "", "")]
        slot, code, flag = m.groups()
        name = "在位" if flag == "present" else "不在位"
        return [_op("present", f"FRU槽位 {slot} {name}", f"FRU槽位 {slot} · S{code}", name, flag)]

    if func == "dm_send_alert":
        m = RX_ALERT.search(msg)
        if not m:
            return [_raw("alert", msg, "", "")]
        obj, aid, val, clear = m.groups()
        raised = clear == "0"
        return [_op(
            "alert",
            f"{obj} 告警 {aid} {'触发' if raised else '清除'}，值 {val}",
            obj,
            "触发" if raised else "清除",
            "alert_raise" if raised else "alert_clear",
            extra={"alert_id": aid, "value": val, "clear": clear},
        )]

    if func == "brd_pwr_alert_send":
        m = RX_PWR_ALERT.search(msg)
        if not m:
            return [_raw("alert", msg, "", "")]
        slot, code, aid, delta, clear = m.groups()
        raised = clear == "0"
        return [_op(
            "alert",
            f"FRU槽位 {slot} 功耗告警 {aid} {'触发' if raised else '清除'}，{delta}",
            f"FRU槽位 {slot} · S{code}",
            "触发" if raised else "清除",
            "pwr_alert_raise" if raised else "pwr_alert_clear",
            extra={"alert_id": aid, "value": delta, "clear": clear},
        )]

    if func == "alert_threshold_set_cb":
        m = RX_TH.search(msg)
        if not m:
            return [_raw("threshold", msg, "", "已设置")]
        obj, aid, val = m.groups()
        return [_op("threshold", f"设置 {obj} 告警 {aid} 阈值 {val}", obj, "已设置", "threshold",
                    extra={"alert_id": aid, "value": val})]

    if func == "as_state_change":
        m = RX_AS.search(msg)
        if not m:
            return [_raw("as", msg, "", "")]
        side, cause = m.group(1), m.group(2).strip()
        cause_cn = CAUSE_WORD.get(cause, cause)
        return [_op(
            "as",
            f"主备变为{AS_WORD.get(side, side)}（{cause_cn}）",
            "MPU",
            AS_WORD.get(side, side),
            "as_change",
        )]

    if func == "handle_as_switch":
        m = RX_AS_REQ.search(msg)
        if not m:
            return []
        src, dst = m.groups()
        return [_op(
            "as",
            f"主备请求：{AS_WORD.get(src, src)} → {AS_WORD.get(dst, dst)}",
            "MPU",
            AS_WORD.get(dst, dst),
            "as_req",
        )]

    if func == "handle_as_hb" and "switch to active" in msg:
        return [_op("as", "心跳判定：优先侧切换到主用", "MPU", "主用", "as_hb")]

    if func == "as_dms_connection_lost":
        return [_op("link", "主用 MPU 失去 DMS 连接，切换到备用", "DMS", "已断开", "mpu_lost")]

    if func == "as_peer_rst":
        return [_op("as", "复位对端", "MPU", "已复位", "peer_rst")]

    if func == "restart_chmc_process":
        return [_op("process", "重启 chmc 进程", "chmc", "已重启", "restart")]

    if func == "wsc_rsp_cb":
        if "CLIENT_ESTABLISHED" in msg:
            return [_op("link", "DMS 已连接", "DMS", "已连接", "conn")]
        if "disconnected" in msg:
            m = RX_REASON.search(msg)
            reason = m.group(1) if m else "?"
            return [_op("link", f"DMS 断开（reason {reason}）", "DMS", "已断开", "disc")]
        return []

    if func == "ws_schedule_reconnect" and "disconnected" in msg:
        m = RX_RETRY.search(msg)
        wait = m.group(1) if m else "?"
        return [_op("link", f"DMS 断开，{wait} 秒后重连", "DMS", "计划重连", "reconn")]

    if func == "dm_egress_batch":
        m = RX_EGRESS_STOP.search(msg)
        if not m:
            return []
        kind, count = m.groups()
        name = {"report": "上报", "alert": "告警", "audit": "审计", "sync": "同步"}.get(kind, kind)
        return [_op("link", f"DMS 断开后停止{name}（{count} 条）", "DMS", "已停止", "egress_stop")]

    if func == "chmc_register" and "trigger ws register" in msg:
        return [_op("link", "向 DMS 发起注册", "DMS", "已注册", "reg")]

    if func == "boards_init" and "finished" in msg:
        return [_op("process", "板卡初始化完成", "chmc", "就绪", "boards")]

    if func == "chassis_slot_init":
        m = RX_CHASSIS.search(msg)
        if not m:
            return [_raw("process", msg, "机箱", "")]
        model, name = m.groups()
        return [_op("process", f"识别机箱 {model}（{name}）", name, "已识别", "chassis")]

    if func == "psu_process_udev_event":
        m = RX_PSU.search(msg)
        if not m:
            return [_raw("psu", msg, "", "")]
        idx, how = m.groups()
        verb = "绑定" if how == "bind" else "解绑"
        return [_op("psu", f"PSU{idx} 驱动{verb}，触发重新初始化", f"PSU{idx}", verb, f"psu_{how}")]

    return []


def _op(cat, title, target, result, stat, extra=None) -> dict:
    item = {
        "cat": cat,
        "title": title,
        "target": target,
        "result": result,
        "stat": stat,
    }
    if extra:
        item["extra"] = extra
    return item


def _raw(cat, msg, target, result) -> dict:
    return {"cat": cat, "title": msg.strip()[:180], "target": target, "result": result, "stat": ""}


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
    counts: Counter[str] = Counter()
    stats: Counter[str] = Counter()
    levels: Counter[str] = Counter()
    periodic: Counter[str] = Counter()
    alert_acc: dict[tuple[str, str], dict] = {}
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
    if c.get("alert") or c.get("threshold"):
        lines.append(
            f"告警上报 {s.get('alert_raise', 0) + s.get('alert_clear', 0):,} 次"
            f"（触发 {s.get('alert_raise', 0):,}，清除 {s.get('alert_clear', 0):,}），"
            f"板卡功耗告警 {s.get('pwr_alert_raise', 0) + s.get('pwr_alert_clear', 0):,} 次，"
            f"阈值设置 {s.get('threshold', 0):,} 次。"
        )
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
        "issue_group_count": len(analysis.issue_groups),
    }


def self_test() -> None:
    cases = [
        ("handle_ctrl_power", "I", "ctrl power, type: 0, chassis slot: 4, action: wakeup", "机箱槽位 4 唤醒"),
        ("handle_ctrl_locate_led", "I", "ctrl locate led, slot: 1, action: 2", "定位灯闪烁"),
        ("handle_ctrl_locate_led", "I", "ctrl locate led, slot: 3, action: 0", "定位灯关闭"),
        ("handle_encoding_card_ctrl", "I", "encoding_card_ctrl chassis slot: 3 -> real 5, type: 4", "FRU槽位 5"),
        ("brd_fru_ctrl", "W", "slot#1 (S6) fru ctrl <bc wakeup> rejected: 1102ms since last <bc wakeup> (min 5000)", "被拒绝"),
        ("brd_fru_ctrl", "I", "slot#3 (S10) already at <bc wakeup> target (S10), skip fru ctrl", "跳过"),
        ("brd_power_state_change", "I", "slot#7 (S0) power state -> on", "上电"),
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
    ]
    for func, level, msg, expect in cases:
        specs = classify(func, level, msg)
        if expect is None:
            if specs:
                raise AssertionError(f"expected no op for {msg!r}, got {specs}")
            continue
        if not specs or expect not in specs[0]["title"]:
            raise AssertionError(f"{msg!r} -> {specs!r}, missing {expect!r}")
