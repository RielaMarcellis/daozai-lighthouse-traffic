"""纯函数与账本/采样层单元测试：增量规则、演练解析、首次附着基线、采集器重启、白名单过滤。"""

from __future__ import annotations

import pytest

from lighthouse_traffic.ledger import Ledger
from lighthouse_traffic.overlay import parse_size, split_usage
from lighthouse_traffic.rules import (
    GIB,
    MIB,
    compute_deltas,
    format_bytes,
    is_over,
    merge_totals,
    ranked,
    should_alert,
    total_bytes,
)
from lighthouse_traffic.sampler import Sampler, collect_totals


def doc(instance: str, procs: dict[str, tuple[int, int]], state: str = "running") -> dict:
    """构造采集器 /usage 文档（schema=1）。"""
    return {
        "schema": 1,
        "instance_id": instance,
        "state": state,
        "processes": [{"exe": k, "up_bytes": u, "down_bytes": d} for k, (u, d) in procs.items()],
    }


# ---------- rules ----------

def test_compute_deltas_plain_increment() -> None:
    prev = {"a.exe": (100, 200)}
    cur = {"a.exe": (150, 260), "b.exe": (5, 7)}
    assert compute_deltas(prev, cur) == {"a.exe": (50, 60), "b.exe": (5, 7)}


def test_compute_deltas_counter_reset_takes_current_value() -> None:
    # 计数回退视为采集器内部重置：取当前值，绝不产生负增量。
    assert compute_deltas({"a.exe": (900, 900)}, {"a.exe": (30, 40)}) == {"a.exe": (30, 40)}


def test_compute_deltas_skips_zero_change() -> None:
    assert compute_deltas({"a.exe": (1, 1)}, {"a.exe": (1, 1)}) == {}


def test_merge_ranked_and_threshold() -> None:
    merged = merge_totals({"a.exe": (1 * MIB, 2 * MIB)}, {"a.exe": (1 * MIB, 0), "b.exe": (9, 9)})
    assert merged["a.exe"] == (2 * MIB, 2 * MIB)
    assert total_bytes(merged) == 4 * MIB + 18
    # 按合计降序，同分按名称升序
    assert [r[0] for r in ranked({"z.exe": (5, 5), "a.exe": (5, 5), "m.exe": (9, 0)})] == [
        "a.exe",
        "z.exe",
        "m.exe",
    ]
    assert is_over(200 * MIB + 1, 200 * MIB) and not is_over(200 * MIB, 200 * MIB)


def test_should_alert_once_per_day() -> None:
    assert should_alert(2 * GIB, GIB, None, "2026-12-04")
    assert not should_alert(2 * GIB, GIB, "2026-12-04", "2026-12-04")
    assert should_alert(2 * GIB, GIB, "2026-12-03", "2026-12-04")
    assert not should_alert(GIB, GIB, None, "2026-12-04")


def test_format_bytes_units() -> None:
    assert format_bytes(512) == "512B"
    assert format_bytes(210 * MIB).endswith("M")
    assert format_bytes(GIB + GIB // 20).endswith("G")


# ---------- overlay ----------

@pytest.mark.parametrize(
    "text, expected",
    [("210MB", 210 * MIB), ("1.05GB", int(1.05 * GIB)), ("512K", 512 * 1024), ("1G", GIB), (" 2 mb ", 2 * MIB)],
)
def test_parse_size_accepts_common_forms(text: str, expected: int) -> None:
    assert parse_size(text) == expected


@pytest.mark.parametrize("text", ["", "abc", "-5MB", "9999TB", "1.2.3GB"])
def test_parse_size_rejects_bad_input(text: str) -> None:
    with pytest.raises(ValueError):
        parse_size(text)


def test_split_usage_conserves_total() -> None:
    split = split_usage(1000)
    # 分摊后总量不超过原值，且与原值差距不超过分摊取整误差（每档至多 1 字节）。
    assert 1000 - len(split) <= sum(u + d for u, d in split.values()) <= 1000
    assert set(split) == {"drill-heavy.exe", "drill-mid.exe", "drill-light.exe"}


# ---------- sampler / ledger ----------

NOW = 1_796_000_000.0  # 固定时间基准，分钟对齐由 minute_ts 处理


def test_first_attach_only_sets_baseline(tmp_path) -> None:
    ledger = Ledger(tmp_path / "l.sqlite3")
    sampler = Sampler(ledger)
    # 首次附着：采集器累计值含 daemon 启动前的历史，不得计入当前分钟。
    accrued = sampler.ingest(doc("i1", {"chrome.exe": (500 * MIB, 500 * MIB)}), NOW, frozenset({"chrome.exe"}))
    assert accrued == {}
    assert ledger.totals_since(0) == {}
    # 之后的增量才入账。
    accrued = sampler.ingest(doc("i1", {"chrome.exe": (500 * MIB + 10, 500 * MIB + 20)}), NOW + 60, frozenset({"chrome.exe"}))
    assert accrued == {"chrome.exe": (10, 20)}
    ledger.close()


def test_whitelist_filters_but_cursor_advances_for_all(tmp_path) -> None:
    ledger = Ledger(tmp_path / "l.sqlite3")
    sampler = Sampler(ledger)
    sampler.ingest(doc("i1", {"chrome.exe": (0, 0), "other.exe": (0, 0)}), NOW, frozenset({"chrome.exe"}))
    accrued = sampler.ingest(
        doc("i1", {"chrome.exe": (7, 8), "other.exe": (100, 100)}), NOW + 60, frozenset({"chrome.exe"})
    )
    assert accrued == {"chrome.exe": (7, 8)}
    assert ledger.totals_since(0) == {"chrome.exe": (7, 8)}
    assert ledger.load_cursor()["other.exe"] == (100, 100)
    ledger.close()


def test_collector_restart_credits_new_counts_without_double_count(tmp_path) -> None:
    ledger = Ledger(tmp_path / "l.sqlite3")
    sampler = Sampler(ledger)
    sampler.ingest(doc("i1", {"chrome.exe": (1000, 1000)}), NOW, frozenset({"chrome.exe"}))
    sampler.ingest(doc("i1", {"chrome.exe": (1100, 1100)}), NOW + 60, frozenset({"chrome.exe"}))
    # 采集器重启：实例号变化，累计从 0 重新计数，新值整体视为新流量入账。
    accrued = sampler.ingest(doc("i2", {"chrome.exe": (30, 40)}), NOW + 120, frozenset({"chrome.exe"}))
    assert accrued == {"chrome.exe": (30, 40)}
    assert ledger.totals_since(0) == {"chrome.exe": (130, 140)}
    # 重启后再次采样只计增量。
    accrued = sampler.ingest(doc("i2", {"chrome.exe": (35, 41)}), NOW + 180, frozenset({"chrome.exe"}))
    assert accrued == {"chrome.exe": (5, 1)}
    ledger.close()


def test_restart_survives_reopen(tmp_path) -> None:
    path = tmp_path / "l.sqlite3"
    ledger = Ledger(path)
    Sampler(ledger).ingest(doc("i1", {"chrome.exe": (0, 0)}), NOW, frozenset({"chrome.exe"}))
    ledger.close()
    # 重新打开账本（模拟守护进程重启）后，游标与实例号仍生效，不会把历史当作首次附着重算。
    ledger = Ledger(path)
    sampler = Sampler(ledger)
    accrued = sampler.ingest(doc("i1", {"chrome.exe": (9, 9)}), NOW + 60, frozenset({"chrome.exe"}))
    assert accrued == {"chrome.exe": (9, 9)}
    ledger.close()


def test_collect_totals_skips_invalid_entries() -> None:
    raw = {
        "processes": [
            {"exe": r"C:\Apps\Chrome.EXE", "up_bytes": 1, "down_bytes": 2},
            {"exe": "bad.exe", "up_bytes": -1, "down_bytes": 2},
            {"exe": "", "up_bytes": 1, "down_bytes": 1},
            {"exe": "flag.exe", "up_bytes": True, "down_bytes": 1},
            "not-a-dict",
        ]
    }
    totals = collect_totals(raw)
    assert list(totals) == ["chrome.exe"] and totals["chrome.exe"] == (1, 2)
