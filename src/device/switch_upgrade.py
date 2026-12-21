"""交换板升级：本机开 TFTP，telnet 登录后下载并执行升级包。"""

from __future__ import annotations

import json
import re
import socket
import struct
import threading
import time
from pathlib import Path

from device.fetch import run_dir, valid_ipv4

TFTP_PORT = 69
TELNET_PORT = 23
REBOOT_COMMAND = "reboot"
_SWITCH_FILE = "switch_devices.json"
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_PROMPT = re.compile(r"(?:^|\n)[^\n]*#\s*$")

IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240


def install_name(path: str | Path) -> str:
    name = Path(path).name
    if not _NAME.match(name) or ".." in name:
        raise ValueError("升级包文件名只能包含字母、数字、点、下划线和中横线")
    return name


def load_switch_devices() -> list[str]:
    path = run_dir() / _SWITCH_FILE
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


def save_switch_devices(hosts: list[str]) -> None:
    kept: list[str] = []
    for item in hosts:
        try:
            host = valid_ipv4(item)
        except ValueError:
            continue
        if host not in kept:
            kept.append(host)
    try:
        (run_dir() / _SWITCH_FILE).write_text(
            json.dumps(kept, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
    except OSError:
        return


def local_ip_toward(host: str) -> str:
    """选出访问这台设备时本机使用的 IPv4。"""
    host = valid_ipv4(host)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((host, TFTP_PORT))
        ip = sock.getsockname()[0]
    finally:
        sock.close()
    if not ip or ip.startswith("127."):
        raise OSError("没有找到可供交换板访问的本机 IP")
    return valid_ipv4(ip)


class TftpServer:
    """只读 TFTP。交换板用 tftp -g 或升级脚本从本机取升级包，只提供选中的文件。"""

    def __init__(self, files: str | Path | list[str | Path], port: int = TFTP_PORT) -> None:
        if isinstance(files, (str, Path)):
            files = [files]
        self.files: dict[str, Path] = {}
        for item in files:
            path = Path(item)
            self.files[install_name(path)] = path
        self.port = port
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not self.files:
            raise FileNotFoundError("没有可提供的升级包")
        for path in self.files.values():
            if not path.is_file():
                raise FileNotFoundError(f"升级包文件不存在：{path.name}")
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(("0.0.0.0", self.port))
        except OSError as exc:
            sock.close()
            raise OSError(f"无法在端口 {self.port} 启动 TFTP：{exc}") from exc
        sock.settimeout(0.5)
        self._sock = sock
        self._stop.clear()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def _serve(self) -> None:
        sock = self._sock
        if sock is None:
            return
        while not self._stop.is_set():
            try:
                data, addr = sock.recvfrom(516)
            except socket.timeout:
                continue
            except OSError:
                return
            if len(data) < 4 or struct.unpack("!H", data[:2])[0] != 1:
                continue
            parts = data[2:].split(b"\0")
            filename = parts[0].decode("ascii", "replace") if parts else ""
            path = self.files.get(filename)
            if path is None:
                self._error(sock, addr, 1, "file not found")
                continue
            threading.Thread(target=self._send_file, args=(path, addr), daemon=True).start()

    def _error(self, sock: socket.socket, addr: tuple[str, int], code: int, text: str) -> None:
        packet = struct.pack("!HH", 5, code) + text.encode("ascii", "replace") + b"\0"
        try:
            sock.sendto(packet, addr)
        except OSError:
            return

    def _send_file(self, path: Path, addr: tuple[str, int]) -> None:
        try:
            payload = path.read_bytes()
        except OSError:
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(2)
        try:
            block = 1
            offset = 0
            while True:
                chunk = payload[offset:offset + 512]
                packet = struct.pack("!HH", 3, block) + chunk
                if not self._send_block(sock, packet, addr, block):
                    return
                if len(chunk) < 512:
                    return
                offset += 512
                block = (block + 1) & 0xFFFF
                if block == 0:
                    block = 1
        finally:
            sock.close()

    def _send_block(self, sock: socket.socket, packet: bytes, addr: tuple[str, int], block: int) -> bool:
        for _ in range(8):
            if self._stop.is_set():
                return False
            try:
                sock.sendto(packet, addr)
                reply, peer = sock.recvfrom(516)
            except socket.timeout:
                continue
            except OSError:
                return False
            if peer != addr or len(reply) < 4:
                continue
            opcode, ack = struct.unpack("!HH", reply[:4])
            if opcode == 4 and ack == block:
                return True
            if opcode == 5:
                return False
        return False


class TelnetShell:
    """telnet 登录交换板。出现 login: 后输入 root。"""

    def __init__(self, host: str, port: int = TELNET_PORT) -> None:
        self.host = valid_ipv4(host)
        self.port = port
        self.sock: socket.socket | None = None
        self._pending = bytearray()

    def connect(self) -> None:
        sock = socket.create_connection((self.host, self.port), timeout=8)
        sock.settimeout(1)
        self.sock = sock

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def login_root(self) -> str:
        text = self._read_until(lambda seen: "login:" in seen.lower(), 12, "没有等到登录提示")
        self._send("root")
        seen = self._read_until(
            lambda seen: bool(_PROMPT.search(seen)) or "password:" in seen.lower(),
            12,
            "root 登录后没有出现命令提示",
        )
        if "password:" in seen.lower():
            raise RuntimeError("设备要求输入密码，当前按 root 直接登录")
        return text + seen

    def run(self, command: str, timeout: float) -> tuple[str, bool]:
        """执行一条命令。返回输出，以及连接是否在命令后断开。"""
        self._send(command)
        try:
            text = self._read_until(lambda seen: bool(_PROMPT.search(seen)), timeout, f"命令超时：{command}")
        except ConnectionError:
            return "", True
        return text, False

    def reboot(self, wait: float = 15) -> bool:
        """执行 reboot。设备重启时连接会断开，断开或超时都算已发出。返回连接是否已断开。"""
        self._send(REBOOT_COMMAND)
        try:
            self._read_until(lambda _seen: False, wait, "")
        except ConnectionError:
            return True
        except TimeoutError:
            return False
        return False

    def _send(self, text: str) -> None:
        if self.sock is None:
            raise ConnectionError("telnet 未连接")
        self.sock.sendall(text.encode("ascii") + b"\r\n")

    def _read_until(self, done, timeout: float, message: str) -> str:
        if self.sock is None:
            raise ConnectionError("telnet 未连接")
        deadline = time.monotonic() + timeout
        plain = bytearray()
        while time.monotonic() < deadline:
            self.sock.settimeout(max(0.2, deadline - time.monotonic()))
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                continue
            if not chunk:
                raise ConnectionError("telnet 连接已断开")
            self._pending.extend(chunk)
            plain.extend(self._take_plain())
            text = plain.decode("utf-8", "replace").replace("\r", "")
            if done(text):
                return text
        raise TimeoutError(message)

    def _take_plain(self) -> bytes:
        data = self._pending
        out = bytearray()
        i = 0
        while i < len(data):
            if data[i] != IAC:
                out.append(data[i])
                i += 1
                continue
            if i + 1 >= len(data):
                break
            cmd = data[i + 1]
            if cmd == IAC:
                out.append(IAC)
                i += 2
                continue
            if cmd in (DO, DONT, WILL, WONT):
                if i + 2 >= len(data):
                    break
                opt = data[i + 2]
                if self.sock is not None and cmd == DO:
                    self.sock.sendall(bytes([IAC, WONT, opt]))
                elif self.sock is not None and cmd == WILL:
                    self.sock.sendall(bytes([IAC, DONT, opt]))
                i += 3
                continue
            if cmd == SB:
                end = data.find(bytes([IAC, SE]), i + 2)
                if end < 0:
                    break
                i = end + 2
                continue
            i += 2
        del data[:i]
        return bytes(out)


def app_command(local_ip: str) -> str:
    """升级交换板 APP 的命令。IP 是提供升级包的 TFTP 服务器。"""
    return f"cd /com && ./update-app.sh {valid_ipv4(local_ip)} force"


def _login(host: str, telnet_port: int, progress) -> TelnetShell:
    shell = TelnetShell(host, telnet_port)
    try:
        progress(f"正在 telnet 登录 {host}…")
        shell.connect()
        shell.login_root()
    except Exception:
        shell.close()
        raise
    return shell


def _relogin(host: str, telnet_port: int, progress, wait: float = 90) -> TelnetShell:
    """升级 SWM 后服务可能重启。等 telnet 恢复后重新登录。"""
    deadline = time.monotonic() + wait
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            return _login(host, telnet_port, progress)
        except Exception as exc:  # noqa: BLE001 - keep trying until the board is back
            last = exc
            progress(f"等待 {host} 的 telnet 恢复…")
            time.sleep(3)
    raise RuntimeError(f"SWM 升级后 {host} 的 telnet 没有恢复：{last}")


def upgrade_switch(
    host: str,
    local_ip: str,
    swm_image: str | None,
    progress,
    *,
    app: bool = False,
    telnet_port: int = TELNET_PORT,
) -> str:
    if not swm_image and not app:
        raise ValueError("请选择要升级的内容")
    local_ip = valid_ipv4(local_ip)
    name = install_name(swm_image) if swm_image else ""
    shell = _login(host, telnet_port, progress)
    done: list[str] = []
    try:
        if name:
            fetch = f"tftp -g -r {name} {local_ip}"
            progress(f"{host} 正在下载 {name}…")
            output, dropped = shell.run(fetch, 300)
            if dropped:
                raise RuntimeError("下载升级包时连接断开")
            if _download_failed(output):
                raise RuntimeError(output.strip() or "下载升级包失败")
            install = f"chmod 777 {name} && ./{name}"
            progress(f"{host} 正在升级 SWM 服务组件…")
            output, dropped = shell.run(install, 180)
            if not dropped and _install_failed(output):
                raise RuntimeError(output.strip() or "SWM 升级命令失败")
            done.append("SWM 已升级" if not dropped else "SWM 已执行升级，连接已断开")
            if app:
                shell.close()
                shell = _relogin(host, telnet_port, progress)
        if app:
            progress(f"{host} 正在升级交换板 APP…")
            output, dropped = shell.run(app_command(local_ip), 600)
            if not dropped and _app_failed(output):
                raise RuntimeError(output.strip() or "APP 升级命令失败")
            if dropped:
                done.append("APP 已执行升级，连接已断开，未再发送 reboot")
            else:
                done.append("APP 已升级")
                progress(f"{host} APP 升级完成，正在重启设备系统（reboot）…")
                gone = shell.reboot()
                done.append("已执行 reboot，设备正在重启" if gone else "已发送 reboot")
        return f"{host} " + "，".join(done)
    except Exception as exc:
        if done:
            raise RuntimeError(f"{'，'.join(done)}，之后失败：{exc}") from exc
        raise
    finally:
        shell.close()


def _app_failed(output: str) -> bool:
    text = output.lower()
    return any(
        word in text
        for word in ("no such file", "not found", "permission denied", "cannot execute", "failed", "timeout")
    )


def _download_failed(output: str) -> bool:
    text = output.lower()
    return any(word in text for word in ("timeout", "not found", "error", "failed", "can't", "cannot"))


def _install_failed(output: str) -> bool:
    text = output.lower()
    return any(word in text for word in ("no such file", "not found", "permission denied", "cannot execute"))


def upgrade_switches(
    hosts: tuple[str, ...],
    swm_image: str,
    app: bool,
    app_files: tuple[str, ...],
    local_ip: str,
    progress,
) -> str:
    """swm_image 为空就不升级 SWM；app 为真就升级 APP。app_files 是 APP 脚本要从本机取的文件。"""
    served = ([swm_image] if swm_image else []) + list(app_files)
    server = TftpServer(served) if served else None
    lines: list[str] = []
    failed = False
    try:
        if server is not None:
            progress(f"正在启动 TFTP，本机 {local_ip} 端口 {TFTP_PORT}…")
            server.start()
        total = len(hosts)
        for index, host in enumerate(hosts, 1):
            try:
                progress(f"正在升级 {host}（{index}/{total}）…")
                lines.append(upgrade_switch(host, local_ip, swm_image or None, progress, app=app))
            except Exception as exc:  # noqa: BLE001 - one board must not stop the rest
                failed = True
                lines.append(f"{host} 失败：{exc}")
    finally:
        if server is not None:
            server.stop()
    text = "\n".join(lines)
    if failed:
        raise RuntimeError(text)
    return text
