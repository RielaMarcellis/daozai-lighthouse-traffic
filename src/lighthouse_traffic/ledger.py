"""SQLite 账本：分钟级按进程双向桶、采集器累计游标与元数据；重启不丢。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

LEDGER_NAME = "ledger.sqlite3"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS minute_usage (
    minute_ts INTEGER NOT NULL,
    exe TEXT NOT NULL,
    up INTEGER NOT NULL DEFAULT 0,
    down INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (minute_ts, exe)
);
CREATE TABLE IF NOT EXISTS cursor (
    exe TEXT PRIMARY KEY,
    up INTEGER NOT NULL,
    down INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_UPSERT_MINUTE = (
    "INSERT INTO minute_usage (minute_ts, exe, up, down) VALUES (?, ?, ?, ?) "
    "ON CONFLICT(minute_ts, exe) DO UPDATE SET up = up + excluded.up, down = down + excluded.down"
)
_UPSERT_CURSOR = (
    "INSERT INTO cursor (exe, up, down) VALUES (?, ?, ?) "
    "ON CONFLICT(exe) DO UPDATE SET up = excluded.up, down = excluded.down"
)


class Ledger:
    """真实账本。所有写入都在单个事务内完成，避免半写。"""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), timeout=5, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def get_meta(self, key: str) -> str | None:
        row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def load_cursor(self) -> dict[str, tuple[int, int]]:
        rows = self._conn.execute("SELECT exe, up, down FROM cursor").fetchall()
        return {exe: (int(up), int(down)) for exe, up, down in rows}

    def commit_tick(
        self,
        minute_ts: int,
        accrued: dict[str, tuple[int, int]],
        cursor: dict[str, tuple[int, int]],
        instance_id: str,
        *,
        replace_cursor: bool,
    ) -> None:
        """原子写入一次采样：分钟桶累加、游标更新、采集器实例号记录。"""
        with self._conn:
            if replace_cursor:
                self._conn.execute("DELETE FROM cursor")
            for exe, (up, down) in accrued.items():
                self._conn.execute(_UPSERT_MINUTE, (minute_ts, exe, up, down))
            for exe, (up, down) in cursor.items():
                self._conn.execute(_UPSERT_CURSOR, (exe, up, down))
            self._conn.execute(
                "INSERT INTO meta (key, value) VALUES ('instance_id', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (instance_id,),
            )

    def totals_since(self, since_ts: int) -> dict[str, tuple[int, int]]:
        """统计 minute_ts >= since_ts 的按进程双向合计。"""
        rows = self._conn.execute(
            "SELECT exe, SUM(up), SUM(down) FROM minute_usage WHERE minute_ts >= ? GROUP BY exe",
            (since_ts,),
        ).fetchall()
        return {exe: (int(up), int(down)) for exe, up, down in rows}

    def prune_before(self, ts: int) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM minute_usage WHERE minute_ts < ?", (ts,))
