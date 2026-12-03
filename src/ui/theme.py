"""界面颜色、字号和资源路径。"""

from __future__ import annotations

import sys
from pathlib import Path

VERSION = "1.0.0"

BG = "#f4f6f8"
PANEL = "#ffffff"
PANEL2 = "#e8eef3"
LINE = "#b7c3ce"
TEXT = "#1b2430"
MUTED = "#3d4b5c"
GREEN = "#0b6a3c"
AMBER = "#8a5600"
RED = "#b42318"
BLUE = "#1d4f91"
HIT = "#ffe08a"
TONES = {
    "plain": (PANEL, TEXT, "#e4ebf2"),
    "slate": ("#eef2f6", TEXT, "#e0e7ee"),
    "blue": ("#e7f1fb", BLUE, "#d3e4f8"),
    "teal": ("#e5f6f3", "#0f6b62", "#cfeee8"),
    "green": ("#e7f6ee", GREEN, "#d2f0e0"),
    "amber": ("#fff4e4", AMBER, "#ffe4bf"),
    "red": ("#fdecea", RED, "#f8d2ce"),
    "violet": ("#f3eefb", "#62489e", "#e4daf6"),
}

PILLS = [
    ("key", "关键操作"),
    ("power", "电源控制"),
    ("led", "定位灯"),
    ("emu", "编码卡"),
    ("fru", "FRU执行"),
    ("fru_read", "FRU读取"),
    ("as", "主备"),
    ("link", "链路"),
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
