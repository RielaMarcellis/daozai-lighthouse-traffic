"""仅监听 127.0.0.1 的 HTTP 服务：快照端点供岛仔只读注入，演练端点供命令行调用。"""

from __future__ import annotations

import json
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .engine import Engine

SNAPSHOT_PATH = "/api/daozai/lighthouse/snapshot"
SNAPSHOT_ALIAS_PATH = "/api/daozai/snapshot"
SNAPSHOT_PATHS = (SNAPSHOT_PATH, SNAPSHOT_ALIAS_PATH)
DRILL_PATH = "/api/daozai/lighthouse/drill"
MAX_BODY_BYTES = 4096
HOST = "127.0.0.1"
REQUEST_TIMEOUT_SEC = 5.0


class _LocalHTTPServer(ThreadingHTTPServer):
    """独占本地端口且工作线程 daemon 化，避免 Windows 双实例同绑抢 SQLite 锁或半开连接挂死。"""

    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _handler(engine: Engine) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "LighthouseTraffic/1.0"

        def setup(self) -> None:
            self.request.settimeout(REQUEST_TIMEOUT_SEC)
            super().setup()

        def log_message(self, _fmt: str, *_args: Any) -> None:  # 静默，避免刷屏
            return

        def do_GET(self) -> None:
            if self.path.split("?", 1)[0] in SNAPSHOT_PATHS:
                self._send(200, engine.snapshot())
            else:
                self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:
            if self.path.split("?", 1)[0] != DRILL_PATH:
                self._send(404, {"error": "not_found"})
                return
            # 要求 application/json：跨站表单无法构造该类型，避免网页静默触发演练。
            if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
                self._send(415, {"error": "需要 application/json"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY_BYTES:
                self._send(413, {"error": "请求体过大或长度非法"})
                return
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                self._send(400, {"error": "请求体不是合法 JSON"})
                return
            try:
                self._send(200, _apply_drill(engine, body))
            except (TypeError, ValueError) as exc:
                self._send(400, {"error": str(exc)})

        def _send(self, status: int, payload: dict[str, Any]) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler


def _apply_drill(engine: Engine, body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise TypeError("请求体必须是对象")
    if body.get("clear") is True:
        return {"drill": engine.clear_drill()}
    window, size = body.get("window"), body.get("size")
    if not isinstance(window, str) or not isinstance(size, str):
        raise TypeError("需要 window（4h 或 day）与 size（如 210MB）字段")
    return {"drill": engine.set_drill(window, size)}


def make_server(engine: Engine, port: int) -> ThreadingHTTPServer:
    return _LocalHTTPServer((HOST, port), _handler(engine))
