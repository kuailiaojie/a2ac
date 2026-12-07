"""Authenticated loopback-only UI. No external resources, raw input persistence or CORS."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
import webbrowser

from . import __version__
from .cli import _hint
from .core import ConversionError
from .jobs import JobManager, validate_text

_ASSETS = Path(__file__).with_name("web")
_FILES = {"/": ("index.html", "text/html; charset=utf-8"),
          "/assets/app.css": ("app.css", "text/css; charset=utf-8"),
          "/assets/app.js": ("app.js", "text/javascript; charset=utf-8")}


def diagnostics() -> dict:
    def installed(name: str, candidates: list[Path]) -> bool:
        return shutil.which(name) is not None or any(path.is_file() for path in candidates)

    program_files = Path(os.environ.get("PROGRAMFILES", "C:/Program Files"))
    local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".cache")))
    chrome = installed("google-chrome", [program_files / "Google/Chrome/Application/chrome.exe",
                                       local / "Google/Chrome/Application/chrome.exe", Path("/opt/google/chrome/chrome")])
    edge = installed("msedge", [program_files / "Microsoft/Edge/Application/msedge.exe",
                               Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe"])
    chromium = False
    has_playwright = importlib.util.find_spec("playwright") is not None
    if has_playwright:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            chromium = Path(playwright.chromium.executable_path).is_file()
    return {"python": sys.version.split()[0], "version": __version__, "playwright": has_playwright,
            "browsers": [{"name": "Chrome", "available": chrome}, {"name": "Edge", "available": edge},
                         {"name": "Chromium", "available": chromium}],
            "notes": ["仅检查本地依赖与浏览器文件，不访问授权服务或测试账号。",
                      "可在终端运行 python -m playwright install chromium 安装浏览器。"]}


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = False

    def server_close(self):
        if hasattr(self, "manager"):
            self.manager.close()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    server_version = "a2ac-local"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, *args):
        # URLs/headers/request bodies must never become HTTP logs.
        pass

    def _reply(self, status: int, value, content_type="application/json; charset=utf-8", *, attachment=False):
        raw = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=True).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        if attachment:
            self.send_header("Content-Disposition", 'attachment; filename="a2ac-report.json"')
        try:
            self.end_headers()
            self.wfile.write(raw)
        except (ConnectionError, TimeoutError):
            pass

    def _error(self, code, status=400, line=None):
        data = {"error": code, "message": _hint(code)}
        if line is not None:
            data["line"] = line
        self._reply(status, data)

    def _allowed(self, api: bool) -> bool:
        expected_host = f"127.0.0.1:{self.server.server_port}"
        expected_origin = "http://" + expected_host
        if (self.headers.get("Host") != expected_host or len(self.headers.get_all("Host", [])) != 1
                or self.headers.get("Origin", expected_origin) != expected_origin
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            self._error("forbidden_origin", 403)
            return False
        if api:
            value = self.headers.get("Authorization", "").encode("utf-8")
            expected = ("Bearer " + self.server.token).encode()
            if not secrets.compare_digest(value, expected):
                self._error("unauthorized", 401)
                return False
        return True

    def _body(self) -> dict:
        if (self.headers.get("Content-Type", "").split(";", 1)[0] != "application/json"
                or self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1):
            raise ConversionError("invalid_request")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 12 * 1024 * 1024:
                raise ConversionError("input_too_large")
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError
            return data
        except (ValueError, UnicodeError, OSError):
            raise ConversionError("invalid_request") from None

    def do_GET(self):
        path = urlsplit(self.path).path
        if not self._allowed(path.startswith("/api/")):
            return
        try:
            if path in _FILES:
                name, kind = _FILES[path]
                self._reply(200, (_ASSETS / name).read_bytes(), kind)
            elif path == "/api/state":
                self._reply(200, self.server.manager.state())
            elif path.startswith("/api/jobs/") and path.endswith("/report") and len(path.split("/")) == 5:
                self._reply(200, self.server.manager.report(path.split("/")[3]), attachment=True)
            else:
                self._error("not_found", 404)
        except ConversionError as exc:
            self._error(exc.code, 404 if exc.code == "job_not_found" else 409, exc.line)
        except OSError:
            self._error("static_unavailable", 500)
        except Exception:
            self._error("unexpected_error", 500)

    def do_POST(self):
        if not self._allowed(True):
            return
        try:
            data = self._body()
            path = urlsplit(self.path).path
            if path == "/api/validate":
                accounts = validate_text(data.get("text"))
                self._reply(200, {"valid": True, "total": len(accounts), "lines": [account.line for account in accounts]})
            elif path == "/api/jobs":
                job = self.server.manager.start(data.get("text"), data.get("options", {}))
                self._reply(201, job)
            elif path == "/api/diagnostics":
                self._reply(200, diagnostics())
            elif path.startswith("/api/jobs/") and path.endswith("/stop") and len(path.split("/")) == 5:
                self._reply(200, self.server.manager.stop(path.split("/")[3]))
            else:
                self._error("not_found", 404)
        except ConversionError as exc:
            status = 409 if exc.code in ("job_busy", "report_unavailable") else 404 if exc.code == "job_not_found" else 400
            self._error(exc.code, status, exc.line)
        except Exception:
            self._error("unexpected_error", 500)


def create_server(*, port: int = 8765, manager: JobManager | None = None) -> LocalServer:
    server = LocalServer(("127.0.0.1", port), Handler)
    server.token = secrets.token_urlsafe(32)
    server.manager = manager or JobManager()
    return server


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="a2ac ui", description="启动仅限本机访问的中文 WebUI")
    parser.add_argument("--port", type=int, default=8765, help="本机端口，默认 8765；0 表示自动选择")
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("port must be 0..65535")
    try:
        server = create_server(port=args.port)
    except OSError:
        print("webui_port_unavailable：端口不可用，请使用 a2ac ui --port 8766。", file=sys.stderr)
        return 2
    url = f"http://127.0.0.1:{server.server_port}/#token={server.token}"
    print(f"a2ac {__version__} · 本地控制台\n{url}\n仅在本机打开此链接，不要分享会话链接。按 Ctrl+C 退出。", flush=True)
    if not args.no_open:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
