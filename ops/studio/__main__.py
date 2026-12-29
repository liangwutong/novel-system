"""Local studio server. No remote binding, cookies, web resources or background sends."""

import argparse
import fcntl
import json
import os
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .service import Service

HERE = Path(__file__).resolve().parent
TYPES = {
    "/": "text/html; charset=utf-8",
    "/ink.png": "image/png",
    "/ui.css": "text/css; charset=utf-8",
    "/app.js": "text/javascript; charset=utf-8",
    "/icons.js": "text/javascript; charset=utf-8",
}


class Local(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def out(self, status, data, mime="application/json; charset=utf-8"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host or self.path not in TYPES:
            return self.out(404, {})
        data = (HERE / ("index.html" if self.path == "/" else self.path[1:])).read_bytes()
        if self.path == "/":
            data = data.replace(b"__SESSION__", self.server.secret.encode())
        self.out(200, data, TYPES[self.path])

    def do_POST(self):
        host = self.server.host
        if (
            self.path != "/api"
            or self.headers.get("Host") != host
            or self.headers.get("Origin") != "http://" + host
            or self.headers.get("X-Studio") != self.server.secret
            or self.headers.get_content_type() != "application/json"
        ):
            return self.out(403, {"error": "请从本机工作台刷新后重试"})
        try:
            size = int(self.headers["Content-Length"])
            if not 0 < size <= 36 * 1024 * 1024:
                raise ValueError("请求超过 36 MiB")
            a = json.loads(self.rfile.read(size))
            if not isinstance(a, dict):
                raise ValueError("请求无效")
            result = self.server.app.run(a)
            self.out(
                200,
                result,
                "application/octet-stream"
                if isinstance(result, bytes)
                else "application/json; charset=utf-8",
            )
        except (KeyError, TypeError, UnicodeError, json.JSONDecodeError, IndexError):
            self.out(400, dict(error="请检查内容、书号或当前工作区"))
        except ValueError as exc:
            self.out(400, dict(error=str(exc)[:160]))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.out(500, dict(error="无法读取该操作的完整结果。请核对项目文件和运行条件后刷新。"))


def main():
    ps = argparse.ArgumentParser()
    ps.add_argument("--port", type=int, default=8672)
    ps.add_argument("--live", action="store_true")
    ps.add_argument("--open", action="store_true")
    args = ps.parse_args()
    os.umask(0o077)
    root = Path.cwd()
    if not (root / "src/novel").is_dir():
        raise SystemExit("请从项目根目录启动")
    if args.live and os.environ.get("NOVEL_EXECUTION") != "live":
        raise SystemExit("需要显式启用正式运行身份")
    home = root / "workspace/studio"
    home.mkdir(parents=True, exist_ok=True)
    with (home / ".local.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("工作台已打开，请使用已有窗口。") from None
        with ThreadingHTTPServer(("127.0.0.1", args.port), Local) as http:
            http.secret = secrets.token_urlsafe()
            http.host = "127.0.0.1:" + str(http.server_port)
            http.app = Service(root, home, args.live)
            url = "http://" + http.host + "/"
            print(
                ("正式运行，逐书确认" if http.app.live else "本地模式，模型外发关闭"),
                url,
                flush=True,
            )
            if args.open:
                import webbrowser

                webbrowser.open(url)
            try:
                http.serve_forever()
            except KeyboardInterrupt:
                http.app.cancel.set()
                if http.app.job:
                    http.app.job.join()


if __name__ == "__main__":
    main()
