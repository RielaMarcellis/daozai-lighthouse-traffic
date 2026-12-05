"""纯规则函数：累计差分、窗口合并、排行、阈值判定与字节格式化。无 IO，便于单测。"""

from __future__ import annotations

import time

Usage = tuple[int, int]

ROLLING_WINDOW_SECONDS = 4 * 3600
RETAIN_SECONDS = 2 * 86400
GIB = 1024**3
MIB = 1024**2
KIB = 1024


def minute_ts(now: float) -> int:
    return int(now) // 60 * 60


def local_day_key(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now))


def local_midnight(now: float) -> int:
    lt = time.localtime(now)
    return int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)))


def compute_deltas(prev: dict[str, Usage], cur: dict[str, Usage]) -> dict[str, Usage]:
    """由两次采样的累计值求增量。计数回退视为采集器内部重置，取当前值。"""
    out: dict[str, Usage] = {}
    for exe, (up, down) in cur.items():
        pu, pd = prev.get(exe, (0, 0))
        du = up - pu if up >= pu else up
        dd = down - pd if down >= pd else down
        if du or dd:
            out[exe] = (du, dd)
    return out


def merge_totals(*maps: dict[str, Usage]) -> dict[str, Usage]:
    out: dict[str, Usage] = {}
    for m in maps:
        for exe, (up, down) in m.items():
            pu, pd = out.get(exe, (0, 0))
            out[exe] = (pu + up, pd + down)
    return out


def total_bytes(totals: dict[str, Usage]) -> int:
    return sum(up + down for up, down in totals.values())


def ranked(totals: dict[str, Usage]) -> list[tuple[str, int, int]]:
    """按双向合计降序，同量按名称升序，返回 (exe, up, down)。"""
    items = [(exe, up, down) for exe, (up, down) in totals.items()]
    items.sort(key=lambda it: (-(it[1] + it[2]), it[0]))
    return items


def is_over(total: int, threshold: int) -> bool:
    return total > threshold


def should_alert(total: int, threshold: int, alerted_day: str | None, today: str) -> bool:
    """当日首次超过阈值才弹窗；同一自然日内不重复。"""
    return is_over(total, threshold) and alerted_day != today


def format_bytes(n: int) -> str:
    """紧凑展示：1.05G / 12.4G / 88G / 512M / 8.5M / 300K。"""
    n = max(int(n), 0)
    if n >= GIB:
        value = n / GIB
        if value < 10:
            return f"{value:.2f}G"
        if value < 100:
            return f"{value:.1f}G"
        return f"{value:.0f}G"
    if n >= MIB:
        value = n / MIB
        return f"{value:.1f}M" if value < 10 else f"{value:.0f}M"
    if n < KIB:
        return f"{n}B"
    return f"{n / KIB:.0f}K"
