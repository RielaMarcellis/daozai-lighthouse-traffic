"""岛仔 plugin-notices v1 原生弹窗客户端（127.0.0.1 TCP 单行 JSON）。

凭据每次请求前重读；缺失或失败只返回结果字典，绝不抛出异常，不阻断监控。
"""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

from .config import NOTICE_SOURCE_ID, notice_cred_path


class NoticeClient:
    def __init__(self, cred_path: Path | None = None, timeout_sec: float = 2.0) -> None:
        self._cred_path = cred_path
        self.timeout_sec = timeout_sec

    def _path(self) -> Path:
        return self._cred_path or notice_cred_path(NOTICE_SOURCE_ID)

    def load_credentials(self) -> dict[str, Any] | None:
        path = self._path()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        if not data.get("host") or not data.get("port") or not data.get("token"):
            return None
        return data

    def notify(self, notice_id: str, title: str, markdown: str) -> dict[str, Any]:
        creds = self.load_credentials()
        if creds is None:
            return {"ok": False, "authorized": False, "error": "not_authorized"}
        payload = {
            "version": int(creds.get("version", 1)),
            "source": str(creds.get("source") or NOTICE_SOURCE_ID),
            "token": str(creds["token"]),
            "method": "notify",
            "id": notice_id[:128],
            "title": title[:120],
            "markdown": markdown,
        }
        try:
            return self._exchange(creds, payload)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return {"ok": False, "authorized": True, "error": type(exc).__name__}

    def _exchange(self, creds: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        with socket.create_connection((str(creds["host"]), int(creds["port"])), timeout=self.timeout_sec) as sock:
            sock.settimeout(self.timeout_sec)
            sock.sendall(raw)
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
        if not buf:
            return {"ok": False, "authorized": True, "error": "empty_response"}
        resp = json.loads(buf.decode("utf-8").splitlines()[0])
        if not isinstance(resp, dict):
            return {"ok": False, "authorized": True, "error": "invalid_response"}
        resp.setdefault("authorized", True)
        return resp
