"""采集器 127.0.0.1:18768/usage 的只读客户端（不走系统代理）。"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from .config import COLLECTOR_PORT

MAX_BODY_BYTES = 1 << 20


class CollectorError(Exception):
    """采集器不可达或返回结构不合法。"""


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch_usage(port: int = COLLECTOR_PORT, timeout: float = 2.0) -> dict[str, Any]:
    url = f"http://127.0.0.1:{port}/usage"
    try:
        with _OPENER.open(url, timeout=timeout) as resp:
            body = resp.read(MAX_BODY_BYTES)
    except (OSError, urllib.error.URLError) as exc:
        raise CollectorError("采集器未运行或不可达") from exc
    try:
        doc = json.loads(body)
    except ValueError as exc:
        raise CollectorError("采集器返回的不是合法 JSON") from exc
    if not isinstance(doc, dict) or doc.get("schema") != 1:
        raise CollectorError("采集器 schema 不匹配")
    return doc
