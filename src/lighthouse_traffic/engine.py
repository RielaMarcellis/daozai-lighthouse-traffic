"""运行引擎：每分钟采样、阈值判定、当日弹窗与演练覆盖。

并发设计（防 18767 快照接口超时）：
- 所有外部慢 I/O（灯塔 prefs 重试读、采集器 HTTP 轮询、岛仔 TCP 弹窗）均在 self._lock 之外执行；
- 状态变更结束时在锁内更新原子快照缓存 self._cached_snapshot；
- HTTP snapshot() 直接返回内存缓存快照，绝不阻塞在 tick() I/O 或 SQLite 查询上。
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from .beacon import BeaconReader, BeaconState
from .collector_client import CollectorError
from .config import Config
from .ledger import Ledger
from .overlay import DrillOverlay, parse_size
from .rules import (
    RETAIN_SECONDS,
    ROLLING_WINDOW_SECONDS,
    Usage,
    format_bytes,
    local_day_key,
    local_midnight,
    merge_totals,
    minute_ts,
    ranked,
    should_alert,
    total_bytes,
)
from .sampler import Sampler
from .snapshot import View, build_snapshot

TOP_ALERT_N = 3


@dataclass(frozen=True)
class _PendingAlert:
    notice_id: str
    title: str
    body: str
    is_real: bool
    day: str


class Engine:
    def __init__(
        self,
        cfg: Config,
        ledger: Ledger,
        beacon_reader: BeaconReader,
        fetch: Callable[[], dict[str, Any]],
        notifier: Any,
        *,
        clock: Callable[[], float] = time.time,
        log: Callable[[str], None] = lambda _msg: None,
    ) -> None:
        self._lock = threading.Lock()
        self._cfg = cfg
        self._ledger = ledger
        self._beacon_reader = beacon_reader
        self._fetch = fetch
        self._notifier = notifier
        self._clock = clock
        self._log = log
        self._sampler = Sampler(ledger)
        self._overlay = DrillOverlay()
        self._beacon = BeaconState()
        self._collector: dict[str, Any] = {"state": "starting", "detail": "尚未采样"}
        self._last_tick: float | None = None
        self._notice: str | None = None
        self._cached_snapshot: dict[str, Any] = self._build_current_snapshot(self._clock())

    def tick(self) -> None:
        """一次完整调度：锁外读灯塔与采集器 -> 锁内入账与刷新快照 -> 锁外发弹窗。"""
        with self._lock:
            prev_beacon = self._beacon

        new_beacon = self._beacon_reader.read(prev_beacon)
        doc: dict[str, Any] | None = None
        fetch_error: str | None = None
        try:
            doc = self._fetch()
        except CollectorError as exc:
            fetch_error = str(exc)

        with self._lock:
            now = self._clock()
            self._beacon = new_beacon
            self._apply_sample(now, doc, fetch_error)
            self._ledger.prune_before(minute_ts(now) - RETAIN_SECONDS)
            self._last_tick = now
            pending = self._prepare_alert(now)
            self._cached_snapshot = self._build_current_snapshot(now)

        if pending is not None:
            self._dispatch_alert(pending)

    def snapshot(self) -> dict[str, Any]:
        """无锁读取最新原子快照缓存，保证 HTTP 响应 < 2ms。"""
        return self._cached_snapshot

    def set_drill(self, window: str, size_text: str) -> dict[str, Any]:
        """注入演练流量（仅内存）；立即刷新快照并判定弹窗。"""
        size = parse_size(size_text)
        with self._lock:
            now = self._clock()
            self._overlay.set_window(window, size)
            pending = self._prepare_alert(now)
            self._cached_snapshot = self._build_current_snapshot(now)
            status = self._overlay.status()

        if pending is not None:
            self._dispatch_alert(pending)
            with self._lock:
                status = self._overlay.status()
        return status

    def clear_drill(self) -> dict[str, Any]:
        with self._lock:
            now = self._clock()
            self._overlay.clear()
            real = self._ledger.totals_since(minute_ts(local_midnight(now)))
            if total_bytes(real) <= self._cfg.daily_threshold_bytes:
                self._notice = None
            self._cached_snapshot = self._build_current_snapshot(now)
            return self._overlay.status()

    def _apply_sample(self, now: float, doc: dict[str, Any] | None, fetch_error: str | None) -> None:
        if fetch_error is not None or doc is None:
            self._collector = {"state": "offline", "detail": fetch_error or "采集器不可达"}
            return
        state = str(doc.get("state") or "unknown")
        self._collector = {"state": state, "detail": doc.get("state_detail") or None}
        # 运行态非 running 或灯塔模式从未读到时不入账：流量留在采集器累计值里，待条件满足后补记。
        if state != "running" or self._beacon.mode is None:
            return
        whitelist = frozenset(self._beacon.include_exes) if self._beacon.mode_supported else frozenset()
        self._sampler.ingest(doc, now, whitelist)

    def _windows(self, now: float) -> tuple[dict[str, Usage], dict[str, Usage]]:
        rolling_since = minute_ts(now) - (ROLLING_WINDOW_SECONDS - 60)
        day_since = minute_ts(local_midnight(now))
        rolling = merge_totals(self._ledger.totals_since(rolling_since), self._overlay.totals("4h"))
        today = merge_totals(self._ledger.totals_since(day_since), self._overlay.totals("day"))
        return rolling, today

    def _build_current_snapshot(self, now: float) -> dict[str, Any]:
        rolling, today = self._windows(now)
        return build_snapshot(
            View(
                now=now,
                collector=dict(self._collector),
                beacon=self._beacon,
                rolling=rolling,
                today=today,
                rolling_threshold=self._cfg.rolling_threshold_bytes,
                daily_threshold=self._cfg.daily_threshold_bytes,
                drill=self._overlay.status(),
                notice=self._notice,
                last_tick=self._last_tick,
            )
        )

    def _prepare_alert(self, now: float) -> _PendingAlert | None:
        today = local_day_key(now)
        threshold = self._cfg.daily_threshold_bytes
        real = self._ledger.totals_since(minute_ts(local_midnight(now)))
        combined = merge_totals(real, self._overlay.totals("day"))
        total = total_bytes(combined)
        marked = self._overlay.alerted_day == today or self._ledger.get_meta("alerted_day") == today
        if not should_alert(total, threshold, today if marked else None, today):
            return None
        is_real = total_bytes(real) > threshold
        # 演练弹窗使用独立 ID 空间，避免在岛仔 plugin-notices 侧污染当日真实告警去重。
        notice_id = f"lighthouse-daily-{today}" if is_real else f"lighthouse-drill-{today}-{self._overlay.drill_seq}"
        top = ranked(combined)[:TOP_ALERT_N]
        return _PendingAlert(
            notice_id=notice_id,
            title=self._alert_title(total),
            body=self._alert_body(total, top),
            is_real=is_real,
            day=today,
        )

    def _dispatch_alert(self, pending: _PendingAlert) -> None:
        result = self._notifier.notify(pending.notice_id, pending.title, pending.body)
        with self._lock:
            now = self._clock()
            if not result.get("ok"):
                error = str(result.get("error") or "send_failed")
                if error != self._notice:
                    self._log(f"当日弹窗未送达：{error}")
                self._notice = error
            else:
                self._notice = None
                if pending.is_real:
                    self._ledger.set_meta("alerted_day", pending.day)
                else:
                    self._overlay.mark_alerted(pending.day)
            self._cached_snapshot = self._build_current_snapshot(now)

    @staticmethod
    def _alert_title(total: int) -> str:
        return f"灯塔今日流量超预警线：{format_bytes(total)}"

    @staticmethod
    def _alert_body(total: int, top: list[tuple[str, int, int]]) -> str:
        lines = [f"今日双向合计 **{format_bytes(total)}**，已超过当日预警线。", "", "耗流 Top 3："]
        for exe, up, down in top:
            lines.append(f"- {exe}：↑{format_bytes(up)} ↓{format_bytes(down)}")
        return "\n".join(lines)
