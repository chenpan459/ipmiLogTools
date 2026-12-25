"""烧录网口 MAC：通过 SSH 读写设备上的 VENDOR_LAN_MAC_ID。"""

from __future__ import annotations

import re
import time

from device.fetch import _client, normalize_host

LAN_MAC_ID = "VENDOR_LAN_MAC_ID"
READ_COMMAND = f"vendor_storage -r {LAN_MAC_ID} -t hex"
REBOOT_COMMAND = "reboot"
_REBOOT_WAIT = 8 * 60
_REBOOT_POLL = 5
_LIVE_MARK = "__MAC_LIVE__"
_IFACE = re.compile(r"^[A-Za-z0-9._-]+$")
_MAC_TEXT = re.compile(r"^[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}$")
_DUMP_LINE = re.compile(
    r"^\s*[0-9A-Fa-f]{4,8}[:\s]\s*((?:[0-9A-Fa-f]{2}(?:\s+|$))+)"
)
_SPACED = re.compile(r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}[ \t:]+){11}[0-9A-Fa-f]{2}(?![0-9A-Fa-f])")
_PACKED = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{24}(?![0-9A-Fa-f])")
_LIVE_LINE = re.compile(r"^([A-Za-z0-9._-]+)\s+([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})\s*$")


def normalize_mac(text: str) -> str:
    """接受冒号、横线或连续 12 位十六进制，返回小写冒号格式。"""
    raw = text.strip().lower().replace("-", "").replace(":", "").replace(" ", "")
    if not re.fullmatch(r"[0-9a-f]{12}", raw):
        raise ValueError("MAC 地址应为 12 位十六进制，例如 26:a5:3a:4d:38:45")
    mac = ":".join(raw[index:index + 2] for index in range(0, 12, 2))
    first = int(raw[0:2], 16)
    if first & 1:
        raise ValueError(f"{mac} 是组播地址，不能用作网口 MAC")
    if raw == "000000000000" or raw == "ffffffffffff":
        raise ValueError(f"{mac} 不能用作网口 MAC")
    return mac


def mac_hex(text: str) -> str:
    """写入 vendor_storage 时使用的 12 位十六进制，不含冒号。"""
    return normalize_mac(text).replace(":", "")


def second_from_eth0(eth0: str) -> str:
    """按 U-Boot 的规则，用 eth0 生成 eth1 的 MAC：首字节加 4。"""
    mac = normalize_mac(eth0)
    first = (int(mac[0:2], 16) + 4) & 0xFF
    return normalize_mac(f"{first:02x}{mac[2:]}")


def write_command(eth0: str, second: str) -> str:
    """12 字节都要写入：前 6 字节是 eth0，后 6 字节是 eth1。两路 MAC 可以相同。"""
    payload = mac_hex(eth0) + mac_hex(second)
    return f"vendor_storage -w {LAN_MAC_ID} -t hex -i {payload}"


def parse_vendor_mac(output: str) -> tuple[str, str]:
    """从 vendor_storage 的十六进制读回里取出 eth0 和 eth1 的 MAC。"""
    data = _vendor_bytes(output)
    if len(data) < 6:
        raise ValueError(output.strip() or "没有读到 VENDOR_LAN_MAC_ID")
    eth0 = normalize_mac(data[:6].hex())
    if len(data) < 12:
        raise ValueError(f"只读到 eth0 {eth0}，不足 12 字节，写入时需要带上 eth1 的 MAC")
    second = normalize_mac(data[6:12].hex())
    return eth0, second


def parse_live_macs(output: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for line in output.splitlines():
        matched = _LIVE_LINE.match(line.strip())
        if not matched or not _IFACE.match(matched.group(1)):
            continue
        try:
            mac = normalize_mac(matched.group(2))
        except ValueError:
            continue
        found.append((matched.group(1), mac))
    return found


def read_lan_mac(host: str, user: str, password: str) -> dict:
    """读取 vendor storage 里的两路 MAC，以及当前网口地址。"""
    host = normalize_host(host)
    client = _client(host, user, password)
    try:
        code, vendor = _run(client, READ_COMMAND, 20)
        if code != 0 or _command_failed(vendor):
            raise RuntimeError(vendor or f"读取 {LAN_MAC_ID} 失败，退出码 {code}")
        eth0, second = parse_vendor_mac(vendor)
        _code, live_text = _run(client, _live_command(), 15)
    finally:
        client.close()
    live = parse_live_macs(live_text)
    return {
        "host": host,
        "eth0": eth0,
        "second": second,
        "live": live,
        "vendor": vendor.strip(),
    }


def burn_lan_mac(host: str, user: str, password: str, eth0: str, second: str, progress) -> str:
    """写入 12 字节 MAC，读回一致后重启，并等到设备恢复。"""
    host = normalize_host(host)
    eth0 = normalize_mac(eth0)
    second = normalize_mac(second)
    command = write_command(eth0, second)
    progress(f"正在写入 {host} 的 MAC…")
    client = _client(host, user, password)
    try:
        code, written = _run(client, command, 20)
        if code != 0 or _command_failed(written):
            raise RuntimeError(written or f"写入 MAC 失败，退出码 {code}")
        progress(f"正在读回 {host} 的 MAC…")
        code, vendor = _run(client, READ_COMMAND, 20)
        if code != 0 or _command_failed(vendor):
            raise RuntimeError(vendor or "写入后读回失败，未重启")
        got_eth0, got_second = parse_vendor_mac(vendor)
        if (got_eth0, got_second) != (eth0, second):
            raise RuntimeError(
                f"读回不一致，未重启。写入 eth0 {eth0}、eth1 {second}，"
                f"读回 eth0 {got_eth0}、eth1 {got_second}"
            )
        progress(f"{host} 读回一致，正在重启…")
        _reboot(client)
    finally:
        client.close()
    info = _wait_after_reboot(host, user, password, eth0, second, progress)
    live = _live_text(info["live"])
    lines = [
        f"{host} 烧录成功",
        f"eth0 {eth0}",
        f"eth1 {second}",
        "读回与写入一致，已执行 reboot",
    ]
    if live:
        lines.append(f"重启后网口 {live}")
    for name, expected in (("eth0", eth0), ("eth1", second)):
        current = next((mac for iface, mac in info["live"] if iface == name), "")
        if current and current != expected:
            lines.append(f"{name} 当前地址仍是 {current}，与写入的 {expected} 不一致")
        elif current:
            lines.append(f"{name} 当前地址 {current}")
    return "\n".join(lines)


def format_read(info: dict) -> str:
    lines = [
        f"{info['host']} 已读取 {LAN_MAC_ID}",
        f"eth0 {info['eth0']}",
        f"eth1 {info['second']}",
    ]
    live = _live_text(info["live"])
    if live:
        lines.append(f"当前网口 {live}")
    if info.get("vendor"):
        lines.append("")
        lines.append(info["vendor"])
    return "\n".join(lines)


def _live_text(live: list[tuple[str, str]]) -> str:
    return "，".join(f"{name} {mac}" for name, mac in live)


def _live_command() -> str:
    return (
        f"echo {_LIVE_MARK}; "
        "for d in /sys/class/net/*; do "
        "n=${d##*/}; "
        "[ \"$n\" = lo ] && continue; "
        "a=$(cat \"$d/address\" 2>/dev/null) || continue; "
        "echo \"$n $a\"; "
        "done"
    )


def _vendor_bytes(output: str) -> bytes:
    dumped = bytearray()
    for line in output.splitlines():
        matched = _DUMP_LINE.match(line)
        if not matched:
            continue
        dumped.extend(int(part, 16) for part in matched.group(1).split())
    if len(dumped) >= 6:
        return bytes(dumped)
    for line in output.splitlines():
        spaced = _SPACED.search(line)
        if spaced:
            parts = re.findall(r"[0-9A-Fa-f]{2}", spaced.group(0))
            return bytes(int(part, 16) for part in parts)
    packed = _PACKED.search(output)
    if packed:
        return bytes.fromhex(packed.group(0))
    colon = re.search(
        r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}"
        r"(?:\s+|(?=[^0-9A-Fa-f:]|$))"
        r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f])",
        output,
    )
    if colon:
        return bytes.fromhex(colon.group(0).replace(":", "").replace(" ", ""))
    raise ValueError(output.strip() or "没有读到 VENDOR_LAN_MAC_ID")


def _command_failed(output: str) -> bool:
    text = output.lower()
    return any(
        word in text
        for word in ("fail", "error", "not found", "no such", "can't open", "cannot open", "usage:")
    )


def _run(client, command: str, timeout: float) -> tuple[int, str]:
    _stdin, stdout, stderr = client.exec_command(command)
    stdout.channel.settimeout(timeout)
    code = stdout.channel.recv_exit_status()
    out = stdout.read().decode("utf-8", "replace").strip()
    err = stderr.read().decode("utf-8", "replace").strip()
    return code, "\n".join(part for part in (out, err) if part)


def _reboot(client) -> None:
    try:
        _stdin, stdout, stderr = client.exec_command(REBOOT_COMMAND)
        stdout.channel.settimeout(5)
        try:
            stdout.read(64)
            stderr.read(256)
        except Exception:
            pass
    except Exception:
        return


def _wait_after_reboot(host: str, user: str, password: str, eth0: str, second: str, progress) -> dict:
    deadline = time.monotonic() + _REBOOT_WAIT
    saw_down = False
    while time.monotonic() < deadline:
        try:
            info = read_lan_mac(host, user, password)
        except Exception:
            saw_down = True
            progress(f"等待 {host} 重启…")
            time.sleep(_REBOOT_POLL)
            continue
        if saw_down:
            if (info["eth0"], info["second"]) != (eth0, second):
                raise RuntimeError(
                    f"重启后读回 eth0 {info['eth0']}、eth1 {info['second']}，"
                    f"与写入的 eth0 {eth0}、eth1 {second} 不一致"
                )
            return info
        progress(f"等待 {host} 开始重启…")
        time.sleep(_REBOOT_POLL)
    raise TimeoutError(f"{host} 在 {_REBOOT_WAIT // 60} 分钟内没有完成重启")
