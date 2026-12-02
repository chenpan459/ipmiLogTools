"""通过 SSH 连接设备，并把 /var/log/ipmi 下的日志拉到本机。"""

from __future__ import annotations

import stat
import sys
from pathlib import Path

REMOTE_LOG_DIR = "/var/log/ipmi"
DEFAULT_USER = "root"
DEFAULT_PASSWORD = "bangyan"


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


def check_device(host: str, user: str, password: str) -> str:
    host = normalize_host(host)
    client = _client(host, user, password)
    try:
        sftp = client.open_sftp()
        try:
            sftp.stat(REMOTE_LOG_DIR)
        finally:
            sftp.close()
    finally:
        client.close()
    return f"已连接 {host}，可以读取 {REMOTE_LOG_DIR}"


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
