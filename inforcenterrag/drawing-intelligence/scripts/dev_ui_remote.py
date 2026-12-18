"""本地审图页面，数据走远程网关。

浏览器打开本机时：

- ``/``、``/login``、``/static/*`` 使用本仓库 ``drawing_review_service/web``
- ``/api/*``（任务、解析结果、图纸文件、登录会话等）转发到 10.0.62.250

用法（在产品根或任意目录）::

    py -3.9 scripts/dev_ui_remote.py
    # http://127.0.0.1:8080/

远程网关开了登录，用那台服务器上的账号登录。改 app.js / index.html / css 后刷新即可。
"""

from __future__ import annotations

import argparse
import http.client
import mimetypes
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

_ROOT = Path(__file__).resolve().parents[1]
_WEB = _ROOT / "pipeline_all" / "drawing_review_service" / "web"
_STATIC = _WEB / "static"

_HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-length",
}

_LOCAL_PAGES = {
    "/": _WEB / "index.html",
    "/index.html": _WEB / "index.html",
    "/login": _WEB / "login.html",
}


def _local_file(url_path: str) -> Path | None:
    if url_path in _LOCAL_PAGES:
        return _LOCAL_PAGES[url_path]
    if not url_path.startswith("/static/"):
        return None
    rel = url_path[len("/static/") :]
    if not rel or ".." in rel.replace("\\", "/").split("/"):
        return None
    candidate = (_STATIC / rel).resolve()
    try:
        candidate.relative_to(_STATIC.resolve())
    except ValueError:
        return None
    if candidate.is_file():
        return candidate
    return None


class RemoteUiHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    remote_base = "http://10.0.62.250:8080"

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch()

    def do_HEAD(self) -> None:  # noqa: N802
        self._dispatch()

    def do_POST(self) -> None:  # noqa: N802
        self._proxy()

    def do_PUT(self) -> None:  # noqa: N802
        self._proxy()

    def do_PATCH(self) -> None:  # noqa: N802
        self._proxy()

    def do_DELETE(self) -> None:  # noqa: N802
        self._proxy()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._proxy()

    def _dispatch(self) -> None:
        path = urlsplit(self.path).path
        local = _local_file(path)
        if local is not None and self.command in ("GET", "HEAD"):
            self._send_file(local)
            return
        self._proxy()

    def _send_file(self, path: Path) -> None:
        data = path.read_bytes()
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
            ctype = f"{ctype}; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return b""
        return self.rfile.read(length)

    def _proxy(self) -> None:
        parts = urlsplit(self.remote_base)
        body = self._read_body()
        headers = {
            key: value
            for key, value in self.headers.items()
            if key.lower() not in _HOP_BY_HOP and key.lower() != "host"
        }
        headers["Host"] = parts.netloc
        if body:
            headers["Content-Length"] = str(len(body))
        conn = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=900)
        try:
            conn.request(self.command, self.path, body=body or None, headers=headers)
            resp = conn.getresponse()
            payload = resp.read()
            self.send_response(resp.status)
            for key, value in resp.getheaders():
                if key.lower() in _HOP_BY_HOP:
                    continue
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if self.command != "HEAD" and payload:
                self.wfile.write(payload)
        except Exception as exc:  # noqa: BLE001 — 开发代理要把上游失败回给浏览器
            message = f"远程网关不可达: {exc}".encode("utf-8")
            self.send_response(502)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(message)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(message)
        finally:
            conn.close()

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="本地审图页面，数据转发到远程网关")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--remote", default="http://10.0.62.250:8080")
    args = parser.parse_args(argv)
    if not (_WEB / "index.html").is_file():
        print(f"找不到本地页面: {_WEB / 'index.html'}", file=sys.stderr)
        return 1
    remote = args.remote.rstrip("/")
    RemoteUiHandler.remote_base = remote
    server = ThreadingHTTPServer((args.host, args.port), RemoteUiHandler)
    print(f"本地页面: http://{args.host}:{args.port}/")
    print(f"远程数据: {remote}")
    print(f"页面目录: {_WEB}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
