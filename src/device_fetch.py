"""通过 SSH 连接设备，读取机框版本，拉取日志，推送并升级系统包，读写 DMS 地址。"""

from __future__ import annotations

import json
import re
import shlex
import stat
import sys
from pathlib import Path

REMOTE_LOG_DIR = "/var/log/ipmi"
OS_RELEASE = "/etc/os-release"
REMOTE_IMAGE_DIR = "/root"
CHMC_CONF = "/etc/ipmi/chmc.conf"
DEFAULT_USER = "root"
DEFAULT_PASSWORD = "bangyan"
_BY_VERSION = re.compile(r"^BY_VERSION=(\"(?P<quoted>[^\"]*)\"|(?P<plain>[^\s#]+))", re.M)
_PACKAGE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_WSS = re.compile(r"wss=(?P<ip>\d{1,3}(?:\.\d{1,3}){3})(?P<gap>\s+)(?P<port>\d{1,5})")
_FRU_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,79}$")
_MAC = re.compile(r"^[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}$")
_FRU_FIELD = re.compile(r"(?i)(?:--)?(mfg|pname|serial|atag|mac1|mac2)\b\s*[:=]?\s*(\S+)")
BLADE_FRU_DEFAULTS = {
    "slot": "8",
    "mfg": "BANGYAN",
    "pname": "BLD-I3-13100-M128-D2T-P-5U8R-S",
    "serial": "a4857d67a2811fe0",
    "atag": "73252889",
}
CHASSIS_FRU_DEFAULTS = {
    "mfg": "BANGYAN",
    "pname": "CBC-HDC05081",
    "serial": "3147bd405ca1d456",
    "atag": "nT8GcaX3Tj3",
    "mac1": "ba:b9:14:65:b8:05",
    "mac2": "26:14:af:46:e4:05",
}


def run_dir() -> Path:
    """软件运行目录。打包后是 exe 所在目录，源码运行时是仓库根目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def normalize_host(host: str) -> str:
    text = host.strip()
    if not text or any(char in text for char in "\\/\0"):
        raise ValueError("请填写设备 IP")
    allowed = set("0123456789ABCDEFabcdef.:-")
    if any(char not in allowed for char in text):
        raise ValueError("IP 地址不正确")
    return text


def local_log_dir(host: str) -> Path:
    folder = normalize_host(host).replace(":", "_")
    return run_dir() / folder


def _client(host: str, user: str, password: str):
    try:
        import paramiko
    except ImportError as exc:
        raise RuntimeError("缺少 paramiko。请先执行 pip install paramiko") from exc
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        host,
        port=22,
        username=user or DEFAULT_USER,
        password=password,
        timeout=8,
        banner_timeout=12,
        auth_timeout=12,
        look_for_keys=False,
        allow_agent=False,
    )
    return client


def parse_by_version(text: str) -> str:
    match = _BY_VERSION.search(text)
    if not match:
        raise ValueError(f"{OS_RELEASE} 里没有 BY_VERSION")
    return match.group("quoted") if match.group("quoted") is not None else match.group("plain")


def _check_dms(ip: str, port: str) -> tuple[str, str]:
    parts = ip.split(".")
    if len(parts) != 4 or any(not part.isdigit() or int(part) > 255 for part in parts):
        raise ValueError("DMS IP 不正确")
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        raise ValueError("DMS 端口不正确")
    return ip, port


def parse_dms_endpoint(text: str) -> tuple[str, str]:
    match = _WSS.search(text)
    if not match:
        raise ValueError(f"{CHMC_CONF} 里没有 wss 地址")
    return _check_dms(match.group("ip"), match.group("port"))


def replace_dms_endpoint(text: str, ip: str, port: str) -> str:
    """只替换 wss 后面的地址和端口，其余内容保持原样。"""
    ip, port = _check_dms(ip.strip(), port.strip())
    match = _WSS.search(text)
    if not match:
        raise ValueError(f"{CHMC_CONF} 里没有 wss 地址")
    return text[: match.start("ip")] + ip + match.group("gap") + port + text[match.end("port") :]


def _read_text(sftp, path: str) -> str:
    with sftp.open(path, "r") as handle:
        return handle.read().decode("utf-8", "replace")


def _write_text(sftp, path: str, text: str) -> None:
    with sftp.open(path, "w") as handle:
        handle.write(text)


def read_dms_endpoint(host: str, user: str, password: str) -> tuple[str, str]:
    host = normalize_host(host)
    client = _client(host, user, password)
    try:
        sftp = client.open_sftp()
        try:
            text = _read_text(sftp, CHMC_CONF)
        finally:
            sftp.close()
    finally:
        client.close()
    return parse_dms_endpoint(text)


def write_dms_endpoint(host: str, user: str, password: str, ip: str, port: str) -> tuple[str, str]:
    host = normalize_host(host)
    ip, port = _check_dms(ip.strip(), port.strip())
    client = _client(host, user, password)
    try:
        sftp = client.open_sftp()
        try:
            original = _read_text(sftp, CHMC_CONF)
            updated = replace_dms_endpoint(original, ip, port)
            _write_text(sftp, CHMC_CONF, updated)
        finally:
            sftp.close()
        _stdin, stdout, stderr = client.exec_command("systemctl restart chmc")
        stdout.channel.settimeout(20)
        code = stdout.channel.recv_exit_status()
        err = stderr.read().decode("utf-8", "replace").strip()
        if code != 0:
            raise RuntimeError(err or f"systemctl restart chmc 失败，退出码 {code}")
    finally:
        client.close()
    return ip, port


def _fru_token(value: str, label: str) -> str:
    text = value.strip()
    if not _FRU_TOKEN.match(text):
        raise ValueError(f"{label} 只能包含字母、数字、点、下划线、加号和中横线")
    return text


def _fru_slot(value: str) -> str:
    text = value.strip()
    if not text.isdigit() or not 1 <= int(text) <= 32:
        raise ValueError("槽位请填 1 到 32 的数字")
    return str(int(text))


def _fru_mac(value: str, label: str) -> str:
    text = value.strip().lower()
    if not _MAC.match(text):
        raise ValueError(f"{label} 格式应为 aa:bb:cc:dd:ee:ff")
    return text


def blade_fru_read_command(slot: str) -> str:
    return shlex.join(["fru-init-i2c.sh", "-r", _fru_slot(slot)])


def blade_fru_write_command(slot: str, mfg: str, pname: str, serial: str, atag: str) -> str:
    return shlex.join([
        "fru-init-i2c.sh",
        _fru_slot(slot),
        "--mfg", _fru_token(mfg, "厂家"),
        "--pname", _fru_token(pname, "产品名"),
        "--serial", _fru_token(serial, "序列号"),
        "--atag", _fru_token(atag, "资产标签"),
    ])


def chassis_fru_read_command() -> str:
    return shlex.join(["fru-init-chassis.sh", "-r"])


def chassis_fru_write_command(mfg: str, pname: str, serial: str, atag: str, mac1: str, mac2: str) -> str:
    return shlex.join([
        "fru-init-chassis.sh",
        "--mfg", _fru_token(mfg, "厂家"),
        "--pname", _fru_token(pname, "产品名"),
        "--serial", _fru_token(serial, "序列号"),
        "--atag", _fru_token(atag, "资产标签"),
        "--mac1", _fru_mac(mac1, "MAC1"),
        "--mac2", _fru_mac(mac2, "MAC2"),
    ])


def parse_fru_fields(text: str, prefer: str = "product") -> dict[str, str]:
    """从读取输出里取出厂家、产品名、序列号、资产标签和 MAC。"""
    keys = ("mfg", "pname", "serial", "atag", "mac1", "mac2")
    found: dict[str, str] = {}
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            named = [name for name in ("board", "product") if isinstance(data.get(name), dict)]
            if prefer in named:
                named.remove(prefer)
                named.insert(0, prefer)
            sources = [data[name] for name in named]
            sources.extend(
                value for value in data.values()
                if isinstance(value, dict) and value not in sources
            )
            sources.append(data)
            for source in sources:
                for key in keys:
                    if key in found:
                        continue
                    value = source.get(key)
                    if isinstance(value, (dict, list)) or value is None:
                        continue
                    text_value = str(value).strip()
                    if text_value:
                        found[key] = text_value
            if found:
                return found
    for key, value in _FRU_FIELD.findall(text):
        cleaned = value.strip().strip(",").strip("\"'")
        if cleaned and key.lower() not in found:
            found[key.lower()] = cleaned
    return found


def run_fru_command(host: str, user: str, password: str, command: str) -> str:
    parts = shlex.split(command)
    if not parts or parts[0] not in {"fru-init-i2c.sh", "fru-init-chassis.sh"}:
        raise ValueError("FRU 命令不正确")
    host = normalize_host(host)
    client = _client(host, user, password)
    try:
        _stdin, stdout, stderr = client.exec_command(command)
        stdout.channel.settimeout(60)
        code = stdout.channel.recv_exit_status()
        out = stdout.read().decode("utf-8", "replace").strip()
        err = stderr.read().decode("utf-8", "replace").strip()
    finally:
        client.close()
    text = "\n".join(part for part in (out, err) if part)
    if code != 0:
        raise RuntimeError(text or f"命令失败，退出码 {code}")
    return text or "完成"


def read_chassis_version(host: str, user: str, password: str) -> str:
    host = normalize_host(host)
    client = _client(host, user, password)
    try:
        sftp = client.open_sftp()
        try:
            sftp.stat(REMOTE_LOG_DIR)
            with sftp.open(OS_RELEASE, "r") as handle:
                text = handle.read().decode("utf-8", "replace")
        finally:
            sftp.close()
    finally:
        client.close()
    return parse_by_version(text)


def package_name(path: str | Path) -> str:
    name = Path(path).name
    if not _PACKAGE_NAME.match(name) or ".." in name:
        raise ValueError("升级包文件名只能包含字母、数字、点、下划线和中横线")
    return name


def remote_image_path(path: str | Path) -> str:
    return f"{REMOTE_IMAGE_DIR}/{package_name(path)}"


def upgrade_command(path: str | Path) -> str:
    remote = remote_image_path(path)
    return (
        f"updateEngine --image_url={remote} --misc=update "
        f"--savepath={remote} --reboot >/tmp/updateEngine.log 2>&1 &"
    )


def push_image(host: str, user: str, password: str, local_path: str, progress) -> str:
    host = normalize_host(host)
    source = Path(local_path)
    if not source.is_file():
        raise FileNotFoundError("请选择升级包")
    remote = remote_image_path(source)
    client = _client(host, user, password)
    try:
        sftp = client.open_sftp()
        try:
            def _tick(done: int, total: int) -> None:
                if total:
                    progress(f"正在推送 {source.name} {done * 100 // total}%")
                else:
                    progress(f"正在推送 {source.name}")

            sftp.put(str(source), remote, callback=_tick)
        finally:
            sftp.close()
    finally:
        client.close()
    return remote


def start_upgrade(host: str, user: str, password: str, local_path: str) -> str:
    host = normalize_host(host)
    command = upgrade_command(local_path)
    client = _client(host, user, password)
    try:
        _stdin, stdout, stderr = client.exec_command(command)
        stdout.channel.settimeout(5)
        try:
            stdout.read(64)
            stderr.read(256)
        except Exception:
            pass
    finally:
        client.close()
    return command


def _list_files(sftp, directory: str, depth: int = 0) -> list[str]:
    if depth > 4:
        return []
    found: list[str] = []
    for item in sftp.listdir_attr(directory):
        name = item.filename
        if name in (".", ".."):
            continue
        remote = f"{directory.rstrip('/')}/{name}"
        mode = item.st_mode or 0
        if stat.S_ISDIR(mode):
            found.extend(_list_files(sftp, remote, depth + 1))
        elif stat.S_ISREG(mode):
            found.append(remote)
    return found


def fetch_logs(host: str, user: str, password: str, progress) -> tuple[Path, int]:
    host = normalize_host(host)
    dest = local_log_dir(host)
    dest.mkdir(parents=True, exist_ok=True)
    client = _client(host, user, password)
    try:
        sftp = client.open_sftp()
        try:
            files = _list_files(sftp, REMOTE_LOG_DIR)
            if not files:
                raise FileNotFoundError(f"{REMOTE_LOG_DIR} 里没有日志文件")
            prefix = REMOTE_LOG_DIR.rstrip("/") + "/"
            for index, remote in enumerate(files, 1):
                relative = remote[len(prefix):] if remote.startswith(prefix) else Path(remote).name
                local = dest / relative
                local.parent.mkdir(parents=True, exist_ok=True)
                progress(f"正在获取 {index}/{len(files)} {relative}")
                sftp.get(remote, str(local))
        finally:
            sftp.close()
    finally:
        client.close()
    return dest, len(files)
