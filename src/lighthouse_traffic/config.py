"""路径、常量与用户配置（config.json，首次运行自动生成默认值）。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

NOTICE_SOURCE_ID = "yuki.lighthouse-traffic"
DAEMON_PORT = 18767
COLLECTOR_PORT = 18768
DEFAULT_ROLLING_4H_MB = 200.0
DEFAULT_DAILY_ALERT_GB = 1.0
EXCLUDED_EXES = frozenset({"dengta.exe", "nekohelper.exe", "lighthouse-etw-collector.exe"})


@dataclass(frozen=True)
class Config:
    """运行参数：4 小时红灯阈值（MB）、当日弹窗阈值（GB）、守护进程端口。"""

    rolling_4h_mb: float = DEFAULT_ROLLING_4H_MB
    daily_alert_gb: float = DEFAULT_DAILY_ALERT_GB
    port: int = DAEMON_PORT

    @property
    def rolling_threshold_bytes(self) -> int:
        return int(self.rolling_4h_mb * 1024 * 1024)

    @property
    def daily_threshold_bytes(self) -> int:
        return int(self.daily_alert_gb * 1024 * 1024 * 1024)


def _env_base(var: str, fallback: str) -> Path:
    value = os.environ.get(var, "").strip()
    return Path(value) if value else Path.home() / fallback


def data_dir() -> Path:
    """账本与日志目录：LOCALAPPDATA 下的 daozai-lighthouse-traffic 子目录。"""
    return (_env_base("LOCALAPPDATA", "AppData/Local") / "daozai-lighthouse-traffic").resolve()


def beacon_prefs_path() -> Path:
    """灯塔 shared_preferences.json（只读）。"""
    return _env_base("APPDATA", "AppData/Roaming") / "BeaconLink" / "BeaconLink" / "shared_preferences.json"


def notice_cred_path(source_id: str = NOTICE_SOURCE_ID) -> Path:
    """Daozai plugin-notices 凭据路径（每次请求前重读）。"""
    return (_env_base("APPDATA", "AppData/Roaming") / "Daozai" / "plugin-notices" / f"{source_id}.json").resolve()


def _positive(value: Any, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return default
    return float(value)


def load_config(path: Path) -> Config:
    """读取 config.json；不存在则写入默认值；损坏则回退默认值且不覆盖文件。"""
    defaults = {"rolling_4h_mb": DEFAULT_ROLLING_4H_MB, "daily_alert_gb": DEFAULT_DAILY_ALERT_GB, "port": DAEMON_PORT}
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(defaults, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return Config()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    port = raw.get("port", DAEMON_PORT)
    if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535:
        port = DAEMON_PORT
    return Config(
        rolling_4h_mb=_positive(raw.get("rolling_4h_mb"), DEFAULT_ROLLING_4H_MB),
        daily_alert_gb=_positive(raw.get("daily_alert_gb"), DEFAULT_DAILY_ALERT_GB),
        port=port,
    )
