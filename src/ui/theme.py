"""界面颜色、字号和资源路径。"""

from __future__ import annotations

import sys
from pathlib import Path

APP_NAME = "mpu助手"
VERSION = "1.0.8"

BG = "#eef1f5"
PANEL = "#ffffff"
PANEL2 = "#f4f7fb"
LINE = "#d5dee8"
TEXT = "#172033"
MUTED = "#5c6b7c"
GREEN = "#0b6a3c"
AMBER = "#8a5600"
RED = "#b42318"
BLUE = "#1d4f91"
ROSE = "#9d255f"
HIT = "#ffe08a"
SOFT = "#f7f9fb"
RULE_BG = "#f6f5fa"
PREVIEW_BG = "#f3faf6"
LINK_BG = "#e7f6ee"
TONES = {
    "plain": (PANEL, TEXT, "#f2f5f8"),
    "slate": ("#f4f7fb", TEXT, "#e7edf3"),
    "blue": ("#e8f1fb", BLUE, "#d5e6f8"),
    "teal": ("#e7f6f3", "#0f6b62", "#d3eeea"),
    "green": ("#e8f6ee", GREEN, "#d3f0e1"),
    "amber": ("#fff6e8", AMBER, "#ffe8c7"),
    "red": ("#fdeeee", RED, "#f8d6d2"),
    "violet": ("#f4f0fb", "#5b458f", "#e6def6"),
    "rose": ("#fbeef4", "#9d255f", "#f4d6e5"),
}

PILLS = [
    ("key", "关键操作"),
    ("power", "电源控制"),
    ("blade_power", "刀片电源"),
    ("led", "定位灯"),
    ("emu", "编码卡"),
    ("fru", "FRU执行"),
    ("fru_read", "FRU读取"),
    ("as", "主备"),
    ("link", "链路"),
    ("ip_push", "IP下发"),
    ("td_mac", "下发T/D MAC"),
    ("version", "版本上报"),
    ("process", "进程"),
    ("psu", "电源模块"),
    ("threshold", "阈值"),
    ("state", "状态变化"),
    ("alert", "告警"),
    ("issue", "异常"),
]


def asset_path(name: str) -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS")) / "assets" / name
    return Path(__file__).resolve().parents[1] / "assets" / name
