"""通过 SSH 连接设备，读取机框版本，拉取日志，推送并升级系统包，读写 DMS 地址。"""

from __future__ import annotations

import json
import queue
import re
import shlex
import stat
import sys
import threading
import time
from pathlib import Path

REMOTE_LOG_DIR = "/var/log/ipmi"
OS_RELEASE = "/etc/os-release"
REMOTE_IMAGE_DIR = "/root"
CHMC_CONF = "/etc/ipmi/chmc.conf"
DEFAULT_HOST = "172.21.65.123"
DEFAULT_USER = "root"
DEFAULT_PASSWORD = "bangyan"
_BY_VERSION = re.compile(r"^BY_VERSION=(\"(?P<quoted>[^\"]*)\"|(?P<plain>[^\s#]+))", re.M)
_PACKAGE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_PACKAGE_VERSION = re.compile(r"v(\d+(?:\.\d+)+)", re.I)
_UPGRADE_WAIT = 15 * 60
_UPGRADE_POLL = 5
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
BLADE_SERIES = ("BLD", "BCU")
BLADE_CPUS = ("I3", "I5", "I7", "X7", "X9", "HG3350", "HG3490", "D2000")
INTEL_BLADE_CPUS = frozenset({"I3", "I5", "I7", "X7", "X9"})
BLADE_CORE_PROCESSORS = ("13100", "12500", "12700T")
BLADE_ULTRA_PROCESSORS = ("388H", "386H", "338H")
BLADE_RESOLUTIONS = (("B", "1080P"), ("S", "2K"), ("P", "4K"))
BLADE_POSITIONS = (("L", "左插板"), ("R", "右插板"), ("V", "竖插板"))
_BLADE_NODE = re.compile(r"^(\d+)U(\d+)([LRV])$")
_BLADE_MEMORY = re.compile(r"^M(\d+)$")
_BLADE_DISK = re.compile(r"^D(\d+)(T)?$")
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
    return Path(__file__).resolve().parents[2]


_HOSTS_FILE = "device_hosts.json"
_UPGRADE_FILE = "upgrade_devices.json"
_HOST_LIMIT = 20
_IPV4 = re.compile(r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$")


def host_list_path() -> Path:
    return run_dir() / _HOSTS_FILE


def valid_ipv4(host: str) -> str:
    text = host.strip()
    matched = _IPV4.fullmatch(text)
    if not matched or any(int(part) > 255 for part in matched.groups()):
        raise ValueError("IP 地址不正确")
    return text


def load_hosts() -> list[str]:
    try:
        data = json.loads(host_list_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    hosts: list[str] = []
    for item in data:
        if not isinstance(item, str):
            continue
        try:
            host = valid_ipv4(item)
        except ValueError:
            continue
        if host not in hosts:
            hosts.append(host)
        if len(hosts) >= _HOST_LIMIT:
            break
    return hosts


def remember_host(host: str) -> list[str]:
    """把用过的设备 IP 记到最前面，下次打开可以直接选。"""
    try:
        host = valid_ipv4(host)
    except ValueError:
        return load_hosts()
    hosts = [host] + [item for item in load_hosts() if item != host]
    hosts = hosts[:_HOST_LIMIT]
    try:
        host_list_path().write_text(json.dumps(hosts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        return hosts
    return hosts


def load_upgrade_devices() -> list[str]:
    path = run_dir() / _UPGRADE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    hosts: list[str] = []
    for item in data:
        if not isinstance(item, str):
            continue
        try:
            host = valid_ipv4(item)
        except ValueError:
            continue
        if host not in hosts:
            hosts.append(host)
    return hosts


def save_upgrade_devices(hosts: list[str]) -> None:
    kept: list[str] = []
    for item in hosts:
        try:
            host = valid_ipv4(item)
        except ValueError:
            continue
        if host not in kept:
            kept.append(host)
    path = run_dir() / _UPGRADE_FILE
    try:
        path.write_text(json.dumps(kept, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        return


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


def compose_blade_pname(
    series: str,
    type_code: str,
    cpu: str,
    processor: str,
    memory: str,
    disk_value: str,
    disk_unit: str,
    gpu: str,
    resolution: str,
    height: str,
    blades: str,
    position: str,
    shared: bool,
) -> str:
    """按计算刀片命名规则拼产品名。方括号字段留空就省略。"""
    series = series.strip().upper()
    if series not in BLADE_SERIES:
        raise ValueError("产品分类请选 BLD 或 BCU")
    type_code = type_code.strip()
    if type_code:
        if not type_code.isdigit() or int(type_code) < 1:
            raise ValueError("类型码需为正整数")
        if series == "BLD" and int(type_code) not in {1, 2, 3}:
            raise ValueError("CPC 类型码只能是 1、2 或 3")
        type_code = str(int(type_code))
    cpu = cpu.strip().upper()
    if cpu not in BLADE_CPUS:
        raise ValueError("CPU 型号不在规则内")
    processor = processor.strip().upper()
    if processor:
        if cpu not in INTEL_BLADE_CPUS:
            raise ValueError("只有 Intel 系列填写处理器型号")
        if not re.fullmatch(r"[A-Z0-9]+", processor):
            raise ValueError("处理器型号只能包含字母和数字")
    memory = memory.strip()
    if not memory.isdigit() or int(memory) < 1:
        raise ValueError("内存请填正整数，单位 GB")
    disk_value = disk_value.strip()
    disk_unit = disk_unit.strip().upper()
    if disk_unit not in {"G", "T"}:
        raise ValueError("磁盘单位请选 G 或 T")
    if not disk_value.isdigit() or int(disk_value) < 1:
        raise ValueError("磁盘容量请填正整数")
    gpu = gpu.strip().upper()
    if gpu and not re.fullmatch(r"[A-Z0-9]+", gpu):
        raise ValueError("显卡型号只能包含字母和数字")
    resolution = resolution.strip().upper()
    if resolution not in {code for code, _label in BLADE_RESOLUTIONS}:
        raise ValueError("分辨率请选 B、S 或 P")
    height, blades, position = height.strip(), blades.strip(), position.strip().upper()
    node = ""
    if height or blades or position:
        if not height.isdigit() or int(height) < 1 or not blades.isdigit() or int(blades) < 1:
            raise ValueError("节点属性需填写机箱高度和刀片数量")
        if position not in {code for code, _label in BLADE_POSITIONS}:
            raise ValueError("插板位置请选 L、R 或 V")
        node = f"{int(height)}U{int(blades)}{position}"
    parts = [series]
    if type_code:
        parts.append(type_code)
    parts.append(cpu)
    if processor:
        parts.append(processor)
    parts.append(f"M{int(memory)}")
    parts.append(f"D{int(disk_value)}" + ("" if disk_unit == "G" else "T"))
    if gpu:
        parts.append(gpu)
    parts.append(resolution)
    if node:
        parts.append(node)
    if shared:
        parts.append("S")
    return "-".join(parts)


def parse_blade_pname(text: str) -> dict[str, str | bool]:
    """把刀片产品名拆回规则字段。无法识别时抛出 ValueError。"""
    segments = [part for part in text.strip().split("-") if part]
    if len(segments) < 5:
        raise ValueError("产品名不符合刀片命名规则")
    index = 0
    series = segments[index].upper()
    if series not in BLADE_SERIES:
        raise ValueError("产品名不符合刀片命名规则")
    index += 1
    type_code = ""
    if index < len(segments) and segments[index].isdigit():
        type_code = str(int(segments[index]))
        index += 1
    if index >= len(segments):
        raise ValueError("产品名不符合刀片命名规则")
    cpu = segments[index].upper()
    if cpu not in BLADE_CPUS:
        raise ValueError("产品名里的 CPU 型号不在规则内")
    index += 1
    processor = ""
    if cpu in INTEL_BLADE_CPUS and index < len(segments) and not _BLADE_MEMORY.match(segments[index].upper()):
        processor = segments[index].upper()
        index += 1
    if index >= len(segments) or not _BLADE_MEMORY.match(segments[index].upper()):
        raise ValueError("产品名缺少内存段")
    memory = str(int(_BLADE_MEMORY.match(segments[index].upper()).group(1)))
    index += 1
    disk_match = _BLADE_DISK.match(segments[index].upper()) if index < len(segments) else None
    if not disk_match:
        raise ValueError("产品名缺少磁盘段")
    disk_value = str(int(disk_match.group(1)))
    disk_unit = "T" if disk_match.group(2) else "G"
    index += 1
    gpu = ""
    if index < len(segments) and segments[index].upper() not in {code for code, _label in BLADE_RESOLUTIONS}:
        gpu = segments[index].upper()
        index += 1
    if index >= len(segments) or segments[index].upper() not in {code for code, _label in BLADE_RESOLUTIONS}:
        raise ValueError("产品名缺少分辨率")
    resolution = segments[index].upper()
    index += 1
    height = blades = position = ""
    node_match = _BLADE_NODE.match(segments[index].upper()) if index < len(segments) else None
    if node_match:
        height = str(int(node_match.group(1)))
        blades = str(int(node_match.group(2)))
        position = node_match.group(3)
        index += 1
    shared = False
    if index < len(segments) and segments[index].upper() == "S":
        shared = True
        index += 1
    if index != len(segments):
        raise ValueError("产品名有无法识别的字段")
    fields: dict[str, str | bool] = {
        "series": series,
        "type_code": type_code,
        "cpu": cpu,
        "processor": processor,
        "memory": memory,
        "disk_value": disk_value,
        "disk_unit": disk_unit,
        "gpu": gpu,
        "resolution": resolution,
        "height": height,
        "blades": blades,
        "position": position,
        "shared": shared,
    }
    compose_blade_pname(**fields)
    return fields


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
            text = _read_text(sftp, OS_RELEASE)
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


def package_version(path: str | Path) -> str:
    """从升级包文件名取出版本号，例如 mpu-os-v2.1.2.15.img → 2.1.2.15。"""
    name = package_name(path)
    stem = name[:-4] if name.lower().endswith(".img") else name
    found = _PACKAGE_VERSION.findall(stem)
    if not found:
        raise ValueError("升级包文件名里没有版本号，例如 mpu-os-v2.1.2.15.img")
    return found[-1]


def versions_match(left: str, right: str) -> bool:
    """只比较版本号的最后三段，2.1.2.18 与 1.2.18 视为一致。"""
    def tail(value: str) -> tuple[str, ...]:
        text = value.strip()
        if text[:1].lower() == "v":
            text = text[1:]
        parts = [part for part in text.split(".") if part]
        return tuple(parts[-3:])

    left_tail = tail(left)
    return len(left_tail) == 3 and left_tail == tail(right)


def read_version_after_reboot(
    host: str, user: str, password: str, progress, previous: str = "", *, timeout: int = _UPGRADE_WAIT,
) -> str:
    """升级命令会重启设备。等到连接中断再恢复后，返回新的 BY_VERSION。"""
    host = normalize_host(host)
    deadline = time.monotonic() + timeout
    saw_down = False
    while time.monotonic() < deadline:
        try:
            version = read_chassis_version(host, user, password)
        except Exception:
            saw_down = True
            progress(f"等待 {host} 重启…")
            time.sleep(_UPGRADE_POLL)
            continue
        changed = bool(previous) and not versions_match(version, previous)
        if saw_down or changed:
            return version
        progress(f"等待 {host} 开始重启…")
        time.sleep(_UPGRADE_POLL)
    raise TimeoutError(f"{host} 在 {timeout // 60} 分钟内没有完成重启")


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


_SHELL_ANSI = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[@-Z\\-_]"
)


def shell_pieces(text: str) -> list[str]:
    """去掉终端颜色码，并把回车、换行和退格拆成单独片段。"""
    cleaned = _SHELL_ANSI.sub("", text).replace("\x7f", "\b")
    return re.findall(r"\r\n|\n|\r|\x08|[^\r\n\x08]+", cleaned)


class ShellSession:
    """保持一条交互式 SSH shell，供界面持续读写。"""

    def __init__(self) -> None:
        self._client = None
        self._channel = None
        self._queue: queue.Queue = queue.Queue()
        self._stop = threading.Event()

    def open(self, host: str, user: str, password: str) -> None:
        host = normalize_host(host)
        client = _client(host, user, password)
        channel = client.invoke_shell(term="xterm", width=120, height=40)
        channel.settimeout(0.2)
        self._client = client
        self._channel = channel
        self._stop.clear()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        channel = self._channel
        while channel is not None and not self._stop.is_set():
            try:
                data = channel.recv(65536)
            except TimeoutError:
                if self._stop.is_set():
                    return
                if channel.exit_status_ready():
                    self._queue.put(None)
                    return
                continue
            except Exception as exc:
                if self._stop.is_set():
                    return
                self._queue.put(exc)
                return
            if not data:
                self._queue.put(None)
                return
            self._queue.put(data.decode("utf-8", "replace"))

    def send(self, text: str) -> None:
        channel = self._channel
        if channel is None or channel.closed:
            raise RuntimeError("SSH 还没有登录")
        channel.send(text)

    def drain(self) -> list:
        items = []
        while True:
            try:
                items.append(self._queue.get_nowait())
            except queue.Empty:
                return items

    def close(self) -> None:
        self._stop.set()
        channel = self._channel
        client = self._client
        self._channel = None
        self._client = None
        if channel is not None:
            try:
                channel.close()
            except Exception:
                pass
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

