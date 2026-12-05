"""灯塔真值与进程白名单的只读解析：仅读白名单键；读取失败保留上次有效值，绝不归零。"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

from .config import EXCLUDED_EXES

SNAPSHOT_KEY = "flutter.ui_snapshot"
MODE_KEY = "flutter.per_app_proxy_mode"
INCLUDE_KEY = "flutter.per_app_proxy_include_list"
QUOTA_FIELDS = ("quota_bytes", "used_bytes", "quota_reset_at", "expire_at", "unlimited", "exceeded")
READ_ATTEMPTS = 3


@dataclass(frozen=True)
class BeaconState:
    """一次成功读取的快照；error 仅记录最近一次读取失败的类别。"""

    quota: dict[str, Any] | None = None
    mode: str | None = None
    include_exes: tuple[str, ...] = ()
    read_at: float | None = None
    error: str | None = None

    @property
    def mode_supported(self) -> bool:
        return self.mode == "include"


def normalize_exe(path_or_name: Any) -> str:
    """取路径末段并小写化，作为进程归一化键。"""
    return re.split(r"[\\/]", str(path_or_name).strip().strip('"'))[-1].strip().lower()


def parse_include_list(raw: Any) -> tuple[str, ...]:
    """解析分号分隔的 include 列表，去重并剔除强制排除项。"""
    if not isinstance(raw, str):
        return ()
    names: list[str] = []
    for part in raw.split(";"):
        name = normalize_exe(part)
        if name and name not in EXCLUDED_EXES and name not in names:
            names.append(name)
    return tuple(names)


def _count(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return int(value)


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def parse_quota(prefs: dict[str, Any]) -> dict[str, Any] | None:
    """从 ui_snapshot 中取 data.me 的六个白名单字段；关键字段缺失时返回 None。"""
    raw = prefs.get(SNAPSHOT_KEY)
    if isinstance(raw, str):
        raw = json.loads(raw)
    data = raw.get("data") if isinstance(raw, dict) else None
    me = data.get("me") if isinstance(data, dict) else None
    if not isinstance(me, dict):
        return None
    total, used = _count(me.get("quota_bytes")), _count(me.get("used_bytes"))
    if total is None or used is None:
        return None
    return {
        "quota_bytes": total,
        "used_bytes": used,
        "quota_reset_at": _text(me.get("quota_reset_at")),
        "expire_at": _text(me.get("expire_at")),
        "unlimited": me.get("unlimited") is True,
        "exceeded": me.get("exceeded") is True,
    }


def parse_prefs(prefs: dict[str, Any], now: float) -> BeaconState | None:
    """把 shared_preferences 字典解析为 BeaconState；快照不完整返回 None。"""
    quota = parse_quota(prefs)
    if quota is None:
        return None
    mode = prefs.get(MODE_KEY)
    return BeaconState(
        quota=quota,
        mode=mode if isinstance(mode, str) else None,
        include_exes=parse_include_list(prefs.get(INCLUDE_KEY)),
        read_at=now,
        error=None,
    )


class BeaconReader:
    """带半写退避的只读读取器。"""

    def __init__(
        self,
        path: Path,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        attempts: int = READ_ATTEMPTS,
    ) -> None:
        self._path = path
        self._sleep = sleep
        self._clock = clock
        self._attempts = max(int(attempts), 1)

    def _load(self) -> dict[str, Any]:
        with open(self._path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError("prefs 顶层不是对象")
        return data

    def read(self, previous: BeaconState) -> BeaconState:
        """读取一次；失败时沿用 previous 的有效字段，只更新 error。"""
        error = "unreadable"
        for attempt in range(self._attempts):
            try:
                state = parse_prefs(self._load(), self._clock())
            except FileNotFoundError:
                return replace(previous, error="missing")
            except (OSError, ValueError, TypeError):
                error = "unreadable"
            else:
                if state is not None:
                    return state
                error = "snapshot_incomplete"
            if attempt + 1 < self._attempts:
                self._sleep(0.3 * (attempt + 1))
        return replace(previous, error=error)
