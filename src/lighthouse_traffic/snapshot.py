"""快照构造：把运行态整理为插件可直接渲染的 JSON（纯函数，无 IO）。"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from .beacon import BeaconState
from .rules import Usage, format_bytes, ranked

SCHEMA = 1
TOP_N = 5


@dataclass(frozen=True)
class View:
    """构造快照所需的全部运行态；由 Engine 在锁内装配。"""

    now: float
    collector: dict[str, Any]
    beacon: BeaconState
    rolling: dict[str, Usage]
    today: dict[str, Usage]
    rolling_threshold: int
    daily_threshold: int
    drill: dict[str, Any]
    notice: str | None
    last_tick: float | None


def _hhmm(ts: float | None) -> str | None:
    return None if ts is None else time.strftime("%H:%M", time.localtime(ts))


def _split_totals(totals: dict[str, Usage]) -> tuple[int, int]:
    up = sum(u for u, _ in totals.values())
    down = sum(d for _, d in totals.values())
    return up, down


def _window_doc(totals: dict[str, Usage], threshold: int) -> dict[str, Any]:
    up, down = _split_totals(totals)
    total = up + down
    return {
        "total_bytes": total,
        "total_text": format_bytes(total),
        "up_bytes": up,
        "down_bytes": down,
        "up_text": format_bytes(up),
        "down_text": format_bytes(down),
        "threshold_bytes": threshold,
        "over": total > threshold,
    }


def _beacon_doc(state: BeaconState) -> dict[str, Any]:
    q = state.quota or {}
    quota, used = q.get("quota_bytes"), q.get("used_bytes")
    remaining = max(quota - used, 0) if isinstance(quota, int) and isinstance(used, int) else None
    return {
        "ready": state.quota is not None,
        "quota_bytes": quota,
        "used_bytes": used,
        "remaining_bytes": remaining,
        "used_text": format_bytes(used) if isinstance(used, int) else None,
        "remaining_text": format_bytes(remaining) if remaining is not None else None,
        "unlimited": bool(q.get("unlimited", False)),
        "exceeded": bool(q.get("exceeded", False)),
        "quota_reset_at": q.get("quota_reset_at"),
        "expire_at": q.get("expire_at"),
        "read_at": _hhmm(state.read_at),
        "error": state.error,
    }


def _top_rows(rolling: dict[str, Usage], today: dict[str, Usage]) -> list[dict[str, Any]]:
    rows = []
    for exe, up, down in ranked(rolling)[:TOP_N]:
        tu, td = today.get(exe, (0, 0))
        rows.append(
            {
                "exe": exe,
                "rolling_up_bytes": up,
                "rolling_down_bytes": down,
                "rolling_text": format_bytes(up + down),
                "up_text": format_bytes(up),
                "down_text": format_bytes(down),
                "today_text": format_bytes(tu + td),
            }
        )
    return rows


def _level(view: View, rolling_total: int) -> str:
    if view.collector.get("state") != "running":
        return "offline"
    if view.beacon.mode is not None and not view.beacon.mode_supported:
        return "unsupported"
    return "over" if rolling_total > view.rolling_threshold else "ok"


def _warnings(view: View) -> list[str]:
    out: list[str] = []
    state = view.collector.get("state")
    if state != "running":
        detail = view.collector.get("detail") or "未运行"
        out.append(f"采集器离线：{detail}（未提权时需一次性 UAC 授权）")
    if view.beacon.mode is not None and not view.beacon.mode_supported:
        out.append("暂不支持当前代理模式（仅 include 白名单模式）")
    if view.beacon.error:
        out.append(f"灯塔数据读取异常（{view.beacon.error}），沿用上次有效值")
    if view.notice:
        out.append(f"原生弹窗未送达：{view.notice}")
    if view.drill.get("active"):
        out.append("演练模式：数字含模拟流量，清空后恢复真实账本")
    return out


def build_snapshot(view: View) -> dict[str, Any]:
    rolling_doc = _window_doc(view.rolling, view.rolling_threshold)
    today_doc = _window_doc(view.today, view.daily_threshold)
    synced_ts = view.last_tick if view.last_tick is not None else view.beacon.read_at
    return {
        "schema": SCHEMA,
        "synced_at": _hhmm(synced_ts),
        "last_tick_at": _hhmm(view.last_tick),
        "observed_at": int(view.last_tick) if view.last_tick is not None else None,
        "level": _level(view, rolling_doc["total_bytes"]),
        "collector": {"state": view.collector.get("state"), "detail": view.collector.get("detail")},
        "beacon": _beacon_doc(view.beacon),
        "mode": {
            "value": view.beacon.mode or "unknown",
            "supported": view.beacon.mode_supported,
        },
        "rolling_4h": rolling_doc,
        "today": today_doc,
        "top": _top_rows(view.rolling, view.today),
        "drill": view.drill,
        "warnings": _warnings(view),
    }
