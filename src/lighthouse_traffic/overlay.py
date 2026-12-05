"""0 流量演练覆盖层：只存内存，不写账本；守护进程重启即清空。"""

from __future__ import annotations

import re

from .rules import Usage

WINDOWS = ("4h", "day")
MAX_DRILL_BYTES = 1 << 40
# 模拟分摊：三个虚构进程，名称带 drill- 前缀便于在弹窗中辨认
FAKE_SPLIT = (("drill-heavy.exe", 0.6), ("drill-mid.exe", 0.3), ("drill-light.exe", 0.1))

_SIZE_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*(K|M|G)?I?B?$", re.IGNORECASE)
_UNIT = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3}


def parse_size(text: str) -> int:
    """解析 210MB / 1.05GB / 512K / 1G 等写法为字节数；非法输入抛 ValueError。"""
    m = _SIZE_RE.match(text.strip())
    if not m:
        raise ValueError(f"无法识别的流量大小：{text}")
    number, unit = m.group(1), (m.group(2) or "").upper()
    size = int(float(number) * _UNIT[unit])
    if size < 0 or size > MAX_DRILL_BYTES:
        raise ValueError("流量大小超出允许范围")
    return size


def split_usage(total: int) -> dict[str, Usage]:
    out: dict[str, Usage] = {}
    for name, frac in FAKE_SPLIT:
        amount = int(total * frac)
        up = amount // 2
        out[name] = (up, amount - up)
    return out


class DrillOverlay:
    def __init__(self) -> None:
        self._totals: dict[str, dict[str, Usage]] = {w: {} for w in WINDOWS}
        self._alerted_day: str | None = None
        self._drill_seq: int = 1

    @property
    def active(self) -> bool:
        return any(self._totals[w] for w in WINDOWS)

    @property
    def alerted_day(self) -> str | None:
        return self._alerted_day

    @property
    def drill_seq(self) -> int:
        return self._drill_seq

    def mark_alerted(self, day: str) -> None:
        self._alerted_day = day

    def totals(self, window: str) -> dict[str, Usage]:
        return dict(self._totals[window])

    def set_window(self, window: str, total: int) -> None:
        if window not in WINDOWS:
            raise ValueError("窗口只能是 4h 或 day")
        if total < 0 or total > MAX_DRILL_BYTES:
            raise ValueError("流量大小超出允许范围")
        self._totals[window] = split_usage(total) if total > 0 else {}

    def clear(self) -> None:
        for w in WINDOWS:
            self._totals[w] = {}
        self._alerted_day = None
        self._drill_seq += 1

    def status(self) -> dict:
        return {
            "active": self.active,
            "4h_bytes": sum(u + d for u, d in self._totals["4h"].values()),
            "day_bytes": sum(u + d for u, d in self._totals["day"].values()),
            "day_alerted": self._alerted_day is not None,
        }
