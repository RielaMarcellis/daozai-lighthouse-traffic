"""引擎与 HTTP 端点测试：假时钟、假采集器、假通知器；验证非阻塞快照、滑窗回绿、跨零点清零、演练隔离与契约。"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from lighthouse_traffic.beacon import BeaconState
from lighthouse_traffic.collector_client import CollectorError
from lighthouse_traffic.config import Config
from lighthouse_traffic.engine import Engine
from lighthouse_traffic.ledger import Ledger
from lighthouse_traffic.notice import NoticeClient
from lighthouse_traffic.rules import GIB, MIB
from lighthouse_traffic.server import DRILL_PATH, SNAPSHOT_ALIAS_PATH, SNAPSHOT_PATH, make_server

NOW = datetime(2026, 12, 4, 12, 0, 0).timestamp()
WHITELIST = ("chrome.exe",)
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class FakeNotifier:
    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.calls: list[tuple[str, str, str]] = []

    def notify(self, notice_id: str, title: str, markdown: str) -> dict[str, Any]:
        self.calls.append((notice_id, title, markdown))
        return {"ok": True} if self.ok else {"ok": False, "error": "not_authorized"}


class FakeCollector:
    """可切换状态的假采集器，返回与 /usage 同构的文档。"""

    def __init__(self) -> None:
        self.instance = "i1"
        self.state = "running"
        self.procs: dict[str, tuple[int, int]] = {}
        self.fail = False

    def __call__(self) -> dict[str, Any]:
        if self.fail:
            raise CollectorError("连接被拒绝")
        return {
            "schema": 1,
            "instance_id": self.instance,
            "state": self.state,
            "processes": [{"exe": k, "up_bytes": u, "down_bytes": d} for k, (u, d) in self.procs.items()],
        }


class FakeBeacon:
    def __init__(self, mode: str | None = "include") -> None:
        self.state = BeaconState(mode=mode, include_exes=WHITELIST, read_at=NOW) if mode else BeaconState()

    def read(self, _previous: BeaconState) -> BeaconState:
        return self.state


def build(tmp_path: Path, ledger_path: Path | None = None, *, notify_ok: bool = True, cfg: Config | None = None):
    clock = Clock(NOW)
    collector = FakeCollector()
    notifier = FakeNotifier(ok=notify_ok)
    ledger = Ledger(ledger_path or tmp_path / "ledger.sqlite3")
    engine = Engine(
        cfg or Config(rolling_4h_mb=200.0, daily_alert_gb=1.0, port=0),
        ledger,
        FakeBeacon(),
        collector,
        notifier,
        clock=clock,
    )
    return engine, clock, collector, notifier, ledger


def prime(engine: Engine, clock: Clock, collector: FakeCollector) -> None:
    """建立基线：首次附着 tick 只记录累计值，不入账。"""
    collector.procs = {"chrome.exe": (0, 0)}
    engine.tick()


def step(engine: Engine, clock: Clock, collector: FakeCollector, procs: dict[str, tuple[int, int]], seconds: int = 60) -> None:
    clock.t += seconds
    collector.procs = procs
    engine.tick()


# ---------- engine ----------

def test_snapshot_schema_and_rolling_accrual_with_up_down_split(tmp_path: Path) -> None:
    engine, clock, collector, _n, ledger = build(tmp_path)
    prime(engine, clock, collector)
    step(engine, clock, collector, {"chrome.exe": (10 * MIB, 20 * MIB), "other.exe": (99 * MIB, 99 * MIB)})
    snap = engine.snapshot()
    assert snap["schema"] == 1
    assert snap["level"] == "ok"
    assert snap["observed_at"] == int(clock.t)
    assert snap["rolling_4h"]["total_bytes"] == 30 * MIB
    assert snap["rolling_4h"]["up_bytes"] == 10 * MIB
    assert snap["rolling_4h"]["down_bytes"] == 20 * MIB
    assert snap["rolling_4h"]["up_text"] and snap["rolling_4h"]["down_text"]
    assert snap["today"]["total_bytes"] == 30 * MIB
    assert snap["today"]["up_bytes"] == 10 * MIB
    assert snap["today"]["down_bytes"] == 20 * MIB
    assert [row["exe"] for row in snap["top"]] == ["chrome.exe"]
    assert snap["mode"] == {"value": "include", "supported": True}
    ledger.close()


def test_rolling_over_threshold_turns_over_then_recovers_after_4h(tmp_path: Path) -> None:
    engine, clock, collector, _n, ledger = build(tmp_path)
    prime(engine, clock, collector)
    step(engine, clock, collector, {"chrome.exe": (210 * MIB, 0)})
    snap = engine.snapshot()
    assert snap["rolling_4h"]["over"] is True
    assert snap["level"] == "over"

    # 推进 241 分钟（无新增流量），4 小时滑窗自然过期后应自动恢复绿灯。
    step(engine, clock, collector, {"chrome.exe": (210 * MIB, 0)}, seconds=241 * 60)
    snap2 = engine.snapshot()
    assert snap2["rolling_4h"]["total_bytes"] == 0
    assert snap2["rolling_4h"]["over"] is False
    assert snap2["level"] == "ok"
    ledger.close()


def test_natural_day_midnight_resets_today_and_allows_next_day_alert(tmp_path: Path) -> None:
    engine, clock, collector, notifier, ledger = build(tmp_path)
    prime(engine, clock, collector)
    step(engine, clock, collector, {"chrome.exe": (GIB + 10 * MIB, 0)})
    assert len(notifier.calls) == 1
    assert notifier.calls[0][0] == "lighthouse-daily-2026-12-04"

    # 跨过本机自然日 00:00（次日 00:05），今日统计清零。
    clock.t = datetime(2026, 12, 5, 0, 5, 0).timestamp()
    engine.tick()
    snap = engine.snapshot()
    assert snap["today"]["total_bytes"] == 0

    # 次日再次破 1 GB 应重新触发当日弹窗。
    step(engine, clock, collector, {"chrome.exe": (2 * GIB + 20 * MIB, 0)})
    assert len(notifier.calls) == 2
    assert notifier.calls[1][0] == "lighthouse-daily-2026-12-05"
    ledger.close()


def test_collector_offline_is_reported(tmp_path: Path) -> None:
    engine, clock, collector, _n, ledger = build(tmp_path)
    prime(engine, clock, collector)
    collector.fail = True
    clock.t += 60
    engine.tick()
    snap = engine.snapshot()
    assert snap["collector"]["state"] == "offline"
    assert snap["level"] == "offline"
    assert any("采集器离线" in w for w in snap["warnings"])
    ledger.close()


def test_drill_alerts_use_isolated_id_and_recovers_after_clear(tmp_path: Path) -> None:
    engine, clock, collector, notifier, ledger = build(tmp_path)
    prime(engine, clock, collector)
    engine.set_drill("day", "1.05GB")
    assert len(notifier.calls) == 1
    notice_id, title, body = notifier.calls[0]
    assert notice_id.startswith("lighthouse-drill-2026-12-04-")
    assert "超预警线" in title
    assert "drill-heavy.exe" in body  # 点名 Top 3
    # 再次触发（同一演练会话）不重复弹窗。
    engine.set_drill("day", "1.1GB")
    engine.tick()
    assert len(notifier.calls) == 1
    # 清空后恢复真实账本：今日用量归零，且同日真实超标可正常发出 lighthouse-daily-* 弹窗。
    engine.clear_drill()
    snap = engine.snapshot()
    assert snap["drill"]["active"] is False
    assert snap["today"]["total_bytes"] == 0

    step(engine, clock, collector, {"chrome.exe": (GIB + 20 * MIB, 0)})
    assert len(notifier.calls) == 2
    assert notifier.calls[1][0] == "lighthouse-daily-2026-12-04"
    ledger.close()


def test_drill_4h_turns_red_then_green(tmp_path: Path) -> None:
    engine, clock, collector, _n, ledger = build(tmp_path)
    prime(engine, clock, collector)
    engine.set_drill("4h", "210MB")
    assert engine.snapshot()["level"] == "over"
    engine.clear_drill()
    assert engine.snapshot()["level"] == "ok"
    ledger.close()


def test_real_alert_is_persisted_across_restart(tmp_path: Path) -> None:
    path = tmp_path / "ledger.sqlite3"
    engine, clock, collector, notifier, ledger = build(tmp_path, path)
    prime(engine, clock, collector)
    step(engine, clock, collector, {"chrome.exe": (GIB + 10 * MIB, 0)})
    assert len(notifier.calls) == 1
    ledger.close()
    # 守护进程重启后，当日已弹过的窗口不得重复弹。
    engine2, clock2, collector2, notifier2, ledger2 = build(tmp_path, path)
    clock2.t = clock.t + 60
    collector2.procs = {"chrome.exe": (GIB + 10 * MIB, 0)}
    collector2.instance = "i1"
    engine2.tick()
    engine2.tick()
    assert notifier2.calls == []
    ledger2.close()


def test_notify_failure_is_surfaced_retried_and_cleared_on_clear_drill(tmp_path: Path) -> None:
    engine, clock, collector, notifier, ledger = build(tmp_path, notify_ok=False)
    prime(engine, clock, collector)
    engine.set_drill("day", "1.05GB")
    snap = engine.snapshot()
    assert any("原生弹窗未送达" in w for w in snap["warnings"])

    # 清空演练后，演练遗留的弹窗失败告警应一并清除。
    engine.clear_drill()
    assert not any("原生弹窗未送达" in w for w in engine.snapshot()["warnings"])

    # 重新演练并在下一轮恢复后重试成功。
    engine.set_drill("day", "1.05GB")
    notifier.ok = True
    engine.tick()
    assert len(notifier.calls) == 3
    ledger.close()


def test_unsupported_mode_warns_marks_unsupported_and_accrues_nothing(tmp_path: Path) -> None:
    clock = Clock(NOW)
    collector = FakeCollector()
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    engine = Engine(Config(port=0), ledger, FakeBeacon(mode="exclude"), collector, FakeNotifier(), clock=clock)
    collector.procs = {"chrome.exe": (0, 0)}
    engine.tick()
    step(engine, clock, collector, {"chrome.exe": (50 * MIB, 0)})
    snap = engine.snapshot()
    assert snap["rolling_4h"]["total_bytes"] == 0
    assert snap["level"] == "unsupported"
    assert any("暂不支持当前代理模式" in w for w in snap["warnings"])
    ledger.close()


# ---------- server ----------

@pytest.fixture()
def running_server(tmp_path: Path):
    engine, clock, collector, _n, ledger = build(tmp_path)
    prime(engine, clock, collector)
    server = make_server(engine, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield base, engine
    finally:
        server.shutdown()
        server.server_close()
        ledger.close()


def _request(url: str, *, method: str = "GET", body: bytes | None = None, ctype: str | None = None):
    req = urllib.request.Request(url, data=body, method=method)
    if ctype:
        req.add_header("Content-Type", ctype)
    try:
        with _OPENER.open(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def test_get_snapshot_and_alias(running_server) -> None:
    base, _engine = running_server
    status, doc = _request(base + SNAPSHOT_PATH)
    assert status == 200 and doc["schema"] == 1
    status2, doc2 = _request(base + SNAPSHOT_ALIAS_PATH)
    assert status2 == 200 and doc2["schema"] == 1


def test_get_snapshot_never_blocked_by_slow_tick_io(tmp_path: Path) -> None:
    """P0-2 核心回归：tick() 中采集器阻塞 1.5s 时，HTTP 快照接口必须在 <200ms 内返回。"""
    entered = threading.Event()
    release = threading.Event()

    def slow_fetch() -> dict[str, Any]:
        entered.set()
        release.wait(timeout=3.0)
        return {"schema": 1, "instance_id": "i1", "state": "running", "processes": []}

    ledger = Ledger(tmp_path / "ledger.sqlite3")
    engine = Engine(Config(port=0), ledger, FakeBeacon(), slow_fetch, FakeNotifier(), clock=Clock(NOW))
    server = make_server(engine, 0)
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    tick_thread = threading.Thread(target=engine.tick, daemon=True)
    tick_thread.start()
    assert entered.wait(timeout=1.0)
    try:
        t0 = time.monotonic()
        status, doc = _request(base + SNAPSHOT_PATH)
        elapsed = time.monotonic() - t0
        assert status == 200 and doc["schema"] == 1
        assert elapsed < 0.25, f"snapshot blocked by slow tick: {elapsed:.3f}s"
    finally:
        release.set()
        tick_thread.join(timeout=2.0)
        server.shutdown()
        server.server_close()
        ledger.close()


def test_duplicate_server_bind_is_rejected(tmp_path: Path) -> None:
    engine, _c, _col, _n, ledger = build(tmp_path)
    srv1 = make_server(engine, 0)
    port = srv1.server_address[1]
    try:
        with pytest.raises(OSError):
            srv2 = make_server(engine, port)
            srv2.server_close()
    finally:
        srv1.server_close()
        ledger.close()


def test_post_drill_requires_json_content_type(running_server) -> None:
    base, _engine = running_server
    status, _ = _request(base + DRILL_PATH, method="POST", body=b'{"window":"4h","size":"210MB"}', ctype="text/plain")
    assert status == 415


def test_post_drill_rejects_oversized_body(running_server) -> None:
    base, _engine = running_server
    status, _ = _request(base + DRILL_PATH, method="POST", body=b"{" + b" " * 5000 + b"}", ctype="application/json")
    assert status == 413


def test_post_drill_rejects_bad_json_and_bad_fields(running_server) -> None:
    base, _engine = running_server
    status, _ = _request(base + DRILL_PATH, method="POST", body=b"{not json", ctype="application/json")
    assert status == 400
    status, _ = _request(base + DRILL_PATH, method="POST", body=b'{"window":"week","size":"1MB"}', ctype="application/json")
    assert status == 400
    status, _ = _request(base + DRILL_PATH, method="POST", body=b'{"window":"4h","size":"oops"}', ctype="application/json")
    assert status == 400


def test_post_drill_then_clear(running_server) -> None:
    base, engine = running_server
    status, doc = _request(
        base + DRILL_PATH, method="POST", body=b'{"window":"4h","size":"210MB"}', ctype="application/json"
    )
    assert status == 200 and doc["drill"]["active"] is True
    assert engine.snapshot()["level"] == "over"
    status, doc = _request(base + DRILL_PATH, method="POST", body=b'{"clear":true}', ctype="application/json")
    assert status == 200 and doc["drill"]["active"] is False


def test_unknown_path_is_404(running_server) -> None:
    base, _engine = running_server
    status, _ = _request(base + "/nope")
    assert status == 404


# ---------- notice ----------

def test_notice_without_credentials_is_not_authorized(tmp_path: Path) -> None:
    client = NoticeClient(cred_path=tmp_path / "missing.json")
    result = client.notify("id", "title", "body")
    assert result == {"ok": False, "authorized": False, "error": "not_authorized"}
