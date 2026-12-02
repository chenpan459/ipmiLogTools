"""通过 SSH 连接设备，读取机框版本，拉取日志，推送并升级系统包。"""

from __future__ import annotations

import re
import stat
import sys
from pathlib import Path

REMOTE_LOG_DIR = "/var/log/ipmi"
OS_RELEASE = "/etc/os-release"
REMOTE_IMAGE_DIR = "/root"
DEFAULT_USER = "root"
DEFAULT_PASSWORD = "bangyan"
_BY_VERSION = re.compile(r"^BY_VERSION=(\"(?P<quoted>[^\"]*)\"|(?P<plain>[^\s#]+))", re.M)
_PACKAGE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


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
