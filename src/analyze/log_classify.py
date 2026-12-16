"""把一行 CHMC 日志归成可展示的操作。

这里只判断「这一行是什么操作」，不读文件、不算汇总。
"""

from __future__ import annotations

import re

POWER_WORD = {
    "wakeup": "唤醒",
    "sleep": "休眠",
    "on": "上电",
    "off": "下电",
    "booting": "启动中",
    "unknown": "未知",
    "reset": "复位",
    "hibernate": "深度休眠",
    "all reset": "全部复位",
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
    "fru_read": "FRU读取",
    "power_state": "电源状态",
    "blade_power": "刀片电源",
    "present": "在位",
    "as": "主备",
    "link": "DMS链路",
    "ip_push": "IP下发",
    "td_mac": "下发T/D MAC",
    "version": "版本上报",
    "process": "进程",
    "psu": "电源模块",
    "threshold": "告警阈值",
    "alert": "告警",
    "issue": "异常",
}

KEY_CATS = ("power", "led", "emu", "fru", "as", "link", "ip_push", "td_mac", "version", "process", "psu", "threshold")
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
RX_PWR_CHECK = re.compile(
    r"slot#(\d+)\s+\(S(\d+)\)\s+<([^>]+)>\s+"
    r"(done|boot failed|failed after retry|timeout)"
    r"(?:,\s*query power state:\s*retry\s+(\d+))?"
)
RX_FRU_HEADER = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+Unknown header version\s+(\S+)")
RX_FRU_TIMEOUT = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+fru read timeout")
RX_FRU_PRODUCT = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+FRU product area parse failed")
RX_FRU_SIZE = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+FRU size:\s*(\d+)")
RX_STATE = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+power state\s+->\s+(\w+)")
RX_HOLD = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+(\w+),\s*ignore new state:\s*(\d+)")
RX_PWR_USAGE = re.compile(
    r"slot#(\d+)\s+\(S(\d+)\)\s+brd power:\s*V=([0-9.]+)\s+I=([0-9.]+)\s+P=([0-9.]+)"
)
RX_PWR_QUERY = re.compile(
    r"slot#(\d+)\s+\(S(\d+)\)\s+tx source=(\S+)\s+netfn=\S+\s+cmd=\S+\s+sensor=(\d+)"
)
RX_PWR_REFRESH = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+query power state(?:\s+\(([^)]+)\))?")
RX_PWR_DONE = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+report power state after query:\s*(\S+)")
RX_PWR_SKIP = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+power report in flight, skip force report")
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
RX_CHASSIS = re.compile(
    r"chassis type\s+(\S+)\s+\(([^)]+)\)(?:,\s*dms slots\s+(\d+)\s*-\s*(\d+))?"
)
# DMS 下发的槽位号 → 机箱物理槽位。6U4 日志只写 dms slots 1-4。
CHASSIS_DMS_MAP = {
    "6U4": ((1, 1), (2, 3), (3, 5), (4, 7)),
}
RX_LED_REPLY = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+set fru led state reply\s+(\w+)")
RX_TD_MAC = re.compile(
    r"sent slot=(\d+)\s+mac1=([0-9a-fA-F:]+)\s+mac2=([0-9a-fA-F:]+)"
)
RX_TD_ACK = re.compile(r"(SW-[TD])\s+(\w+)")
RX_DMS_EP = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+notify bmc dms\s+(\S+)")
RX_DMS_EP_REPLY = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+set dms endpoint reply\s+(\w+)")
RX_EMU_REPLY = re.compile(r"slot#(\d+)\s+\(S(\d+)\)\s+encoding card ctrl reply\s+(\w+)")
SIG_HEX = re.compile(r"0x[0-9a-fA-F]+")
SIG_NUM = re.compile(r"\d+")


def power_cn(word: str) -> str:
    return POWER_WORD.get(word, word)


def state_name(code: str, word: str = "") -> str:
    """把传感器状态码说成人能看懂的电源状态。S6 是 BIOS 启动中，不是已经开机。"""
    names = {
        "0": "S0 已开机",
        "5": "S5 下电",
        "6": "S6 BIOS启动中",
        "7": "S7",
        "10": "S10 启动中",
        "11": "S11",
        "255": "未知",
    }
    if code in names:
        return names[code]
    if word:
        return f"S{code} {power_cn(word)}"
    return f"S{code}"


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
            f"机箱槽位 {chassis} / FRU槽位 {real} 设置工作模式 {typ}",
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
        return [_op(
            "fru",
            f"FRU槽位 {slot} 接受{power_cn(action)}",
            f"FRU槽位 {slot}",
            "已接受",
            "fru_accept",
            extra={"slot": int(slot), "action": action, "phase": "accept"},
        )]

    if func == "pwr_ctrl_check":
        m = RX_PWR_CHECK.search(msg)
        if not m:
            return [_raw("fru", msg, "", "")]
        slot, _s, action, outcome, retry = m.groups()
        if action.startswith("bc "):
            action = action[3:]
        name = power_cn(action)
        target = f"FRU槽位 {slot}"
        extra = {"slot": int(slot), "action": action, "phase": outcome}
        if outcome == "done":
            return [_op("power", f"{target} {name}完成", target, "已完成", "fru_done", extra=extra)]
        if outcome == "timeout":
            which = f"，第 {retry} 次查询电源" if retry else ""
            return [_op("power", f"{target} {name}超时{which}", target, "超时", "fru_timeout", extra=extra)]
        if outcome == "failed after retry":
            return [_op("power", f"{target} {name}重试后失败", target, "重试后失败", "fru_fail", extra=extra)]
        return [_op("power", f"{target} {name}启动失败", target, "启动失败", "fru_boot_fail", extra=extra)]

    if func == "bmc_fru_cache":
        m = RX_FRU_HEADER.search(msg)
        if not m:
            return []
        slot, _code, ver = m.groups()
        return [_op(
            "fru_read",
            f"FRU槽位 {slot} 读取失败（未知头版本 {ver}）",
            f"FRU槽位 {slot}",
            "读取失败",
            "fru_read_fail",
            extra={"outcome": "fail", "reason": f"未知头版本 {ver}"},
        )]

    if func == "brd_fru_poll":
        m = RX_FRU_TIMEOUT.search(msg)
        if not m:
            return []
        slot, _code = m.groups()
        return [_op(
            "fru_read",
            f"FRU槽位 {slot} 读取超时",
            f"FRU槽位 {slot}",
            "读取超时",
            "fru_read_fail",
            extra={"outcome": "fail", "reason": "读取超时"},
        )]

    if func == "brd_fru_decode":
        m = RX_FRU_PRODUCT.search(msg)
        if not m:
            return []
        slot, _code = m.groups()
        return [_op(
            "fru_read",
            f"FRU槽位 {slot} 产品区解析失败",
            f"FRU槽位 {slot}",
            "解析失败",
            "fru_read_fail",
            extra={"outcome": "fail", "reason": "产品区解析失败"},
        )]

    if func == "brd_fru_print":
        m = RX_FRU_SIZE.search(msg)
        if not m:
            return []
        slot, _code, size = m.groups()
        return [_op(
            "fru_read",
            f"FRU槽位 {slot} 读取完成，大小 {size}",
            f"FRU槽位 {slot}",
            "已读取",
            "fru_read_ok",
            extra={"outcome": "ok", "reason": f"大小 {size}"},
        )]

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
        return [_op("emu", f"FRU槽位 {slot} 工作模式设置{result}", f"FRU槽位 {slot}", result, "emu_reply")]

    if func == "brd_power_state_change":
        m = RX_STATE.search(msg)
        if not m:
            return [_raw("power_state", msg, "", "")]
        slot, code, state = m.groups()
        label = state_name(code, state)
        return [_op(
            "power_state",
            f"FRU槽位 {slot} 电源变为{power_cn(state)}（{label}）",
            f"FRU槽位 {slot} · {label}",
            power_cn(state),
            f"state_{state}",
            extra={"slot": int(slot), "code": code, "word": state, "phase": "state"},
        )]

    if func == "brd_power_state_cmp":
        m = RX_HOLD.search(msg)
        if not m:
            return []
        slot, _cur, word, held = m.groups()
        label = state_name(held, word)
        target = f"FRU槽位 {slot}"
        return [
            _op(
                "power",
                f"{target} 查询响应：停在 {label}",
                target,
                "已响应",
                "power_rsp",
            ),
            _op(
                "blade_power",
                f"{target} {power_cn(word)}，停在 {label}",
                target,
                "保持",
                "boot_hold",
                listed=False,
                extra={"slot": int(slot), "code": held, "word": word, "phase": "hold"},
            ),
        ]

    if func == "bmc_cmd_get_power_state":
        m = RX_PWR_QUERY.search(msg)
        if not m:
            return [_raw("power", msg, "", "已查询")]
        slot, code, _source, _sensor = m.groups()
        target = f"FRU槽位 {slot}"
        return [_op(
            "power",
            f"{target} 查询电源状态",
            target,
            state_name(code),
            "power_query",
        )]

    if func == "brd_power_state_refresh_query":
        m = RX_PWR_REFRESH.search(msg)
        if not m:
            return [_raw("power", msg, "", "重新查询")]
        slot, code, why = m.groups()
        target = f"FRU槽位 {slot}"
        reason = "控制失败，" if why == "ctrl fail" else ""
        return [_op(
            "power",
            f"{target} {reason}重新查询电源状态",
            target,
            state_name(code),
            "power_requery",
        )]

    if func == "brd_power_state_query_done":
        m = RX_PWR_DONE.search(msg)
        if m:
            slot, _code, state = m.groups()
            target = f"FRU槽位 {slot}"
            return [_op(
                "power",
                f"{target} 查询响应：{power_cn(state)}",
                target,
                "已响应",
                "power_rsp",
            )]
        m = RX_PWR_SKIP.search(msg)
        if m:
            slot, _code = m.groups()
            target = f"FRU槽位 {slot}"
            return [_op(
                "power",
                f"{target} 查询响应已在上报，跳过",
                target,
                "已跳过",
                "power_rsp_skip",
            )]
        return []

    if func == "brd_pwr_usage_on_reply":
        m = RX_PWR_USAGE.search(msg)
        if not m:
            return []
        slot, code, volts, amps, watts = m.groups()
        label = state_name(code)
        return [_op(
            "blade_power",
            f"FRU槽位 {slot} 功耗 {watts}W（{label}）",
            f"FRU槽位 {slot}",
            f"{watts}W",
            "power_sample",
            listed=False,
            extra={
                "slot": int(slot),
                "code": code,
                "volts": float(volts),
                "amps": float(amps),
                "watts": float(watts),
                "phase": "sample",
            },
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

    if func == "sw_slot_notify_on_fru_ready":
        return [_op("td_mac", "机框 FRU 就绪，通知交换板下发槽位和 MAC", "交换T/D", "已通知", "td_mac_ready")]

    if func == "sw_switch_send_slot_once":
        m = RX_TD_MAC.search(msg)
        if not m:
            return [_raw("td_mac", msg, "交换T/D", "已下发")]
        slot, mac1, mac2 = m.groups()
        target = f"槽位 {slot}"
        return [_op(
            "td_mac",
            f"{target} 下发 MAC1 {mac1}、MAC2 {mac2}",
            target,
            "已下发",
            "td_mac_send",
        )]

    if func == "sw_switch_slot_poll_start":
        return [_op("td_mac", "等待交换T/D确认槽位和 MAC", "交换T/D", "等待中", "td_mac_wait")]

    if func == "sw_switch_slot_on_rsp":
        m = RX_TD_ACK.search(msg)
        if not m:
            return [_raw("td_mac", msg, "交换T/D", "")]
        board, how = m.groups()
        name = "交换T板" if board == "SW-T" else "交换D板"
        if how == "acked":
            return [_op("td_mac", f"{name}已确认 MAC 下发", name, "成功", "td_mac_t" if board == "SW-T" else "td_mac_d")]
        return [_op("td_mac", f"{name}未确认 MAC 下发（{how}）", name, "失败", "td_mac_fail")]

    if func == "bmc_dms_ep_send":
        m = RX_DMS_EP.search(msg)
        if not m:
            return [_raw("ip_push", msg, "", "已下发")]
        slot, _code, url = m.groups()
        endpoint = url[6:] if url.startswith("wss://") else url
        target = f"FRU槽位 {slot}"
        return [_op("ip_push", f"{target} 下发 DMS {endpoint}", target, "已下发", "dms_ep")]

    if func == "handle_set_dms_ep_reply":
        m = RX_DMS_EP_REPLY.search(msg)
        if not m:
            return [_raw("ip_push", msg, "", "已应答")]
        slot, _code, how = m.groups()
        target = f"FRU槽位 {slot}"
        if how == "ok":
            return [_op("ip_push", f"{target} DMS 地址设置已应答", target, "已应答", "dms_ep_reply")]
        return [_op("ip_push", f"{target} DMS 地址设置{how}", target, how, "dms_ep_fail")]

    if func == "boards_init" and "finished" in msg:
        return [_op("process", "板卡初始化完成", "chmc", "就绪", "boards")]

    if func == "chassis_slot_init":
        m = RX_CHASSIS.search(msg)
        if not m:
            return [_raw("process", msg, "机箱", "")]
        model, name, dms_lo, dms_hi = m.groups()
        return [_op(
            "process",
            _chassis_title(model, name, dms_lo, dms_hi),
            name,
            "已识别",
            "chassis",
            extra={"model": model},
        )]

    if func == "ws_send" and "report_chassis_version" in msg:
        return [_chassis_version_report(msg)]

    if func == "handle_ws_rx_msg" and '"resmsg":"report_chassis_version"' in msg:
        result = _json_str(msg, "result")
        if result == "0":
            return [_op("version", "DMS 确认机框版本", "机框", "已确认", "ver_ack")]
        shown = result or "?"
        return [_op("version", f"DMS 未确认机框版本（result {shown}）", "机框", "未确认", "ver_fail")]

    if func == "ws_send" and "report_brd_power_status" in msg:
        slot = _json_str(msg, "slot")
        state = _json_str(msg, "bc_power")
        if not slot:
            return [_raw("power", msg, "", "已上报")]
        name = "未知" if state in ("", "none") else power_cn(state)
        target = f"FRU槽位 {slot}"
        return [_op("power", f"{target} 向 DMS 上报电源状态：{name}", target, "已上报", "power_report")]

    if func == "handle_ws_rx_msg" and '"resmsg":"report_brd_power_status"' in msg:
        slot = _json_str(msg, "slot")
        result = _json_str(msg, "result")
        target = f"FRU槽位 {slot}" if slot else "DMS"
        if result == "0":
            return [_op("power", f"DMS 确认 {target} 电源状态", target, "已确认", "power_report_ack")]
        shown = result or "?"
        return [_op("power", f"DMS 未确认 {target} 电源状态（result {shown}）", target, "未确认", "power_report_fail")]

    if func == "psu_process_udev_event":
        m = RX_PSU.search(msg)
        if not m:
            return [_raw("psu", msg, "", "")]
        idx, how = m.groups()
        verb = "绑定" if how == "bind" else "解绑"
        return [_op("psu", f"PSU{idx} 驱动{verb}，触发重新初始化", f"PSU{idx}", verb, f"psu_{how}")]

    return []


_VERSION_FIELDS = (
    ("mpu_app", "MPU应用"),
    ("mpu_sdk", "MPU SDK"),
    ("switch_sdk_t", "交换T SDK"),
    ("switch_app_t", "交换T应用"),
    ("switch_swm_t", "交换T SWM"),
    ("switch_sdk_d", "交换D SDK"),
    ("switch_app_d", "交换D应用"),
    ("switch_swm_d", "交换D SWM"),
)


def _chassis_version_report(msg: str) -> dict:
    parts = []
    dev = _json_str(msg, "dev_id")
    if dev:
        parts.append(f"设备 {dev}")
    for key, label in _VERSION_FIELDS:
        value = _json_str(msg, key)
        if value:
            parts.append(f"{label} {value}")
    if not parts:
        return _raw("version", msg, "机框", "已上报")
    return _op("version", "向 DMS 上报机框版本：" + "，".join(parts), "机框", "已上报", "ver_report")


def _json_str(msg: str, key: str) -> str:
    matched = re.search(rf'"{key}"\s*:\s*"?([^",}}]+)"?', msg)
    return matched.group(1) if matched else ""


def _chassis_title(model: str, name: str, dms_lo: str | None, dms_hi: str | None) -> str:
    title = f"识别机箱 {model}（{name}）"
    pairs = CHASSIS_DMS_MAP.get(model)
    if pairs:
        mapped = "、".join(f"{src}→{dst}" for src, dst in pairs)
        return f"{title}，DMS槽位→机箱槽位 {mapped}"
    if dms_lo and dms_hi:
        return f"{title}，DMS 槽位 {dms_lo}-{dms_hi}"
    return title


def _op(cat, title, target, result, stat, extra=None, listed=True) -> dict:
    item = {
        "cat": cat,
        "title": title,
        "target": target,
        "result": result,
        "stat": stat,
        "listed": listed,
    }
    if extra:
        item["extra"] = extra
    return item


def _raw(cat, msg, target, result) -> dict:
    return {"cat": cat, "title": msg.strip()[:180], "target": target, "result": result, "stat": ""}

