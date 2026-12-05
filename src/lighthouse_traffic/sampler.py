"""采集器累计值 -> 分钟增量：游标持久化、实例号变化视为采集器重启、白名单过滤。"""

from __future__ import annotations

from typing import Any

from .beacon import normalize_exe
from .ledger import Ledger
from .rules import Usage, compute_deltas, minute_ts


def collect_totals(doc: dict[str, Any]) -> dict[str, Usage]:
    """把采集器 processes 列表折叠为 {exe: (up, down)}；非法条目直接跳过。"""
    out: dict[str, Usage] = {}
    for item in doc.get("processes") or []:
        if not isinstance(item, dict):
            continue
        exe = normalize_exe(item.get("exe", ""))
        up, down = item.get("up_bytes"), item.get("down_bytes")
        if not exe or not _is_count(up) or not _is_count(down):
            continue
        pu, pd = out.get(exe, (0, 0))
        out[exe] = (pu + up, pd + down)
    return out


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


class Sampler:
    """维护采集器累计游标。游标对全部进程推进，但只把白名单进程的增量计入账本。"""

    def __init__(self, ledger: Ledger) -> None:
        self._ledger = ledger
        self._cursor = ledger.load_cursor()
        self._instance = ledger.get_meta("instance_id")

    def ingest(self, doc: dict[str, Any], now: float, whitelist: frozenset[str]) -> dict[str, Usage]:
        """写入一次采样并返回本分钟计入账本的白名单增量。"""
        instance = str(doc.get("instance_id") or "")
        # 首次附着（账本从未记录过实例号）：采集器累计值包含 daemon 启动前的历史，只建立基线，不入账。
        first = self._instance is None
        restarted = not first and instance != self._instance
        prev = {} if restarted else self._cursor
        cur = collect_totals(doc)
        accrued: dict[str, Usage] = {}
        if not first:
            accrued = {exe: v for exe, v in compute_deltas(prev, cur).items() if exe in whitelist}
        self._ledger.commit_tick(
            minute_ts(now), accrued, cur, instance, replace_cursor=restarted or first
        )
        self._cursor, self._instance = cur, instance
        return accrued
