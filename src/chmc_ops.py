#!/usr/bin/env python3
"""Local UI for CHMC log operation analysis.

    python3 src/chmc_ops.py
    python3 src/chmc_ops.py --log /path/to/ipmi
    python3 src/chmc_ops.py --log /path/to/chmc.log
    python3 src/chmc_ops.py --check
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ops_analyze import Analysis, analyze, query_rows, self_test, summary_dict

SRC = Path(__file__).resolve().parent
INDEX = SRC / "static" / "index.html"
DEFAULT_LOG = Path("/home/cp/work2/ipmiLogTools/AnalyzedLog/ipmi")


class App:
    def __init__(self, default_log: Path):
        self.default_log = str(default_log)
        self.lock = threading.Lock()
        self.state = "idle"
        self.message = ""
        self.error = ""
        self.job = 0
        self.analysis: Analysis | None = None

    def status(self) -> dict:
        with self.lock:
            payload = {
                "state": self.state,
                "message": self.message,
                "error": self.error,
                "default_path": self.default_log,
            }
            if self.analysis is not None and self.state == "ready":
                payload["summary"] = summary_dict(self.analysis)
            return payload

    def start(self, raw_path: str) -> None:
        path = str(Path(raw_path).expanduser())
        with self.lock:
            self.job += 1
            job = self.job
            self.state = "running"
            self.message = "正在分析…"
            self.error = ""
        threading.Thread(target=self._run, args=(path, job), daemon=True).start()

    def _run(self, path: str, job: int) -> None:
        try:
            def progress(text: str) -> None:
                with self.lock:
                    if self.job == job:
                        self.message = text

            progress(f"正在分析 {path}")
            result = analyze(path, progress=progress)
            with self.lock:
                if self.job != job:
                    return
                self.analysis = result
                self.state = "ready"
                self.message = f"分析完成，用时 {result.elapsed:.1f} 秒"
                self.error = ""
        except Exception as exc:  # noqa: BLE001 - surface to the UI
            with self.lock:
                if self.job != job:
                    return
                self.state = "error"
                self.error = str(exc)
                self.message = "分析失败"

    def require(self) -> Analysis:
        with self.lock:
            if self.analysis is None:
                raise RuntimeError("还没有分析结果")
            return self.analysis


def _json(handler: BaseHTTPRequestHandler, code: int, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def _read_json(handler: BaseHTTPRequestHandler) -> dict:
    length = int(handler.headers.get("Content-Length") or 0)
    if length > 1_000_000:
        raise ValueError("请求过大")
    raw = handler.rfile.read(length) if length else b"{}"
    data = json.loads(raw.decode("utf-8") or "{}")
    if not isinstance(data, dict):
        raise ValueError("请求必须是 JSON 对象")
    return data


def browse(raw: str) -> dict:
    path = Path(raw or "/").expanduser().resolve()
    selected = None
    if path.is_file():
        selected = path.name
        path = path.parent
    if not path.is_dir():
        raise FileNotFoundError(f"目录不存在：{path}")
    dirs = []
    files = []
    try:
        children = sorted(path.iterdir(), key=lambda p: p.name.lower())
    except OSError as exc:
        raise PermissionError(f"无法读取目录：{path}") from exc
    for child in children:
        if child.name.startswith("."):
            continue
        try:
            if child.is_dir():
                dirs.append({"name": child.name, "path": str(child)})
            elif child.is_file():
                files.append({"name": child.name, "path": str(child), "size": child.stat().st_size})
        except OSError:
            continue
    parent = None if path.parent == path else str(path.parent)
    return {
        "path": str(path),
        "parent": parent,
        "selected": selected,
        "dirs": dirs[:500],
        "files": files[:500],
        "truncated": len(dirs) + len(files) > 1000,
    }


def read_context(analysis: Analysis, raw_path: str, line: int, start: int, end: int) -> dict:
    path = str(Path(raw_path).expanduser().resolve())
    if path not in analysis.allowed:
        raise PermissionError("只能打开本次分析过的日志文件")
    meta = next((item for item in analysis.files if item["path"] == path), None)
    total = meta["lines"] if meta else 0
    if line < 1:
        line = 1
    if start <= 0 and end <= 0:
        start = max(1, line - 80)
        end = line + 80
    start = max(1, start)
    end = max(start, end)
    if end - start > 2000:
        end = start + 2000
    rows = []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for n, text in enumerate(fh, 1):
            if n < start:
                continue
            if n > end:
                break
            rows.append({"n": n, "text": text.rstrip("\n")})
            total = max(total, n)
    return {
        "path": path,
        "file": Path(path).name,
        "line": line,
        "start": start,
        "end": rows[-1]["n"] if rows else start,
        "total": total,
        "rows": rows,
    }


def open_external(analysis: Analysis, raw_path: str) -> None:
    path = str(Path(raw_path).expanduser().resolve())
    if path not in analysis.allowed:
        raise PermissionError("只能打开本次分析过的日志文件")
    subprocess.Popen(
        ["xdg-open", path],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args) -> None:
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            try:
                if path == "/":
                    self._html()
                elif path == "/api/status":
                    _json(self, 200, app.status())
                elif path == "/api/browse":
                    _json(self, 200, browse((qs.get("path") or [app.default_log])[0]))
                elif path == "/api/ops":
                    analysis = app.require()
                    cat = (qs.get("cat") or ["key"])[0]
                    q = (qs.get("q") or [""])[0]
                    file_name = (qs.get("file") or [""])[0]
                    order = (qs.get("order") or ["asc"])[0]
                    offset = int((qs.get("offset") or ["0"])[0])
                    limit = int((qs.get("limit") or ["100"])[0])
                    _json(self, 200, query_rows(analysis, cat, q, file_name, order, offset, limit))
                elif path == "/api/groups":
                    analysis = app.require()
                    kind = (qs.get("kind") or ["alert"])[0]
                    if kind == "issue":
                        rows = analysis.issue_groups[:80]
                    else:
                        rows = analysis.alert_groups
                    _json(self, 200, {"rows": rows, "total": len(rows)})
                elif path == "/api/context":
                    analysis = app.require()
                    _json(self, 200, read_context(
                        analysis,
                        (qs.get("path") or [""])[0],
                        int((qs.get("line") or ["1"])[0]),
                        int((qs.get("start") or ["0"])[0]),
                        int((qs.get("end") or ["0"])[0]),
                    ))
                else:
                    _json(self, 404, {"error": "未找到"})
            except Exception as exc:  # noqa: BLE001
                _json(self, 400, {"error": str(exc)})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            try:
                data = _read_json(self)
                if parsed.path == "/api/analyze":
                    target = str(data.get("path") or "").strip()
                    if not target:
                        raise ValueError("请选择目录或文件")
                    app.start(target)
                    _json(self, 200, {"ok": True, "state": "running"})
                elif parsed.path == "/api/open":
                    open_external(app.require(), str(data.get("path") or ""))
                    _json(self, 200, {"ok": True})
                else:
                    _json(self, 404, {"error": "未找到"})
            except Exception as exc:  # noqa: BLE001
                _json(self, 400, {"error": str(exc)})

        def _html(self) -> None:
            body = INDEX.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    return Handler


def serve(host: str, port: int, log_path: Path, open_browser: bool, auto: bool) -> None:
    app = App(log_path)
    if auto and log_path.exists():
        app.start(str(log_path))
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    url = f"http://{host}:{port}/"
    print(f"日志操作分析已启动：{url}")
    print(f"默认日志：{log_path}")
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        httpd.server_close()


def check(log_path: Path) -> int:
    self_test()
    print("classifier ok")
    result = analyze(log_path)
    for line in result.brief:
        print(line)
    print(
        f"events={len(result.events)} issues={len(result.issues)} "
        f"elapsed={result.elapsed:.1f}s power={result.counts.get('power', 0)}"
    )
    if log_path.is_dir() and log_path.resolve() == DEFAULT_LOG.resolve():
        if result.line_count != 1_735_844:
            print(f"unexpected line count {result.line_count}", file=sys.stderr)
            return 1
        if result.stats.get("power_wakeup") != 479 or result.stats.get("power_sleep") != 387:
            print(f"unexpected power stats {result.stats}", file=sys.stderr)
            return 1
        if result.levels.get("E") != 1:
            print(f"unexpected errors {result.levels}", file=sys.stderr)
            return 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="分析 CHMC 日志里的操作，并在界面中打开原文")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--log", default=str(DEFAULT_LOG), help="启动时分析的目录或文件")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-auto", action="store_true", help="启动时不自动分析")
    parser.add_argument("--check", action="store_true", help="解析自检后退出")
    args = parser.parse_args()
    log_path = Path(args.log).expanduser()
    if args.check:
        raise SystemExit(check(log_path))
    serve(args.host, args.port, log_path, not args.no_browser, not args.no_auto)


if __name__ == "__main__":
    main()
