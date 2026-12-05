"""灯塔 prefs 白名单只读与隐私红线、半写退避重试、include 归一与防双计、config 与安装脚本单测。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from lighthouse_traffic.beacon import (
    BeaconReader,
    BeaconState,
    normalize_exe,
    parse_include_list,
    parse_prefs,
)
from lighthouse_traffic.config import Config, load_config
from lighthouse_traffic.snapshot import View, build_snapshot

SENSITIVE_PREFS = {
    "flutter.ui_snapshot": json.dumps(
        {
            "data": {
                "me": {
                    "quota_bytes": 60 * 1024**3,
                    "used_bytes": 12 * 1024**3,
                    "quota_reset_at": "2026-12-24T01:00:00+08:00",
                    "expire_at": "2027-11-24T01:00:00+08:00",
                    "unlimited": False,
                    "exceeded": False,
                    "email": "secret-user@example.com",
                    "token": "secret-jwt-token-xyz",
                }
            }
        }
    ),
    "flutter.per_app_proxy_mode": "include",
    "flutter.per_app_proxy_include_list": (
        r'C:\Program Files\Google\Chrome\Application\Chrome.EXE;'
        r"D:\Program Files\BeaconLink\dengta.exe;"
        r"D:\Program Files\BeaconLink\NekoHelper.exe;"
        r"C:\tools\lighthouse-etw-collector.exe;"
        r"C:\Apps\chrome.exe;"
        r"C:\Apps\Gemini.exe"
    ),
    "flutter.backend_base_url": "https://secret-backend.invalid/api",
    "flutter.native_device_id": "SECRET-DEVICE-ID-9999",
    "flutter.onion-warp-account": "SECRET-WARP-KEY-8888",
}


def test_parse_prefs_whitelist_only_and_zero_sensitive_leak() -> None:
    state = parse_prefs(SENSITIVE_PREFS, 1_796_000_000.0)
    assert state is not None
    assert state.quota == {
        "quota_bytes": 60 * 1024**3,
        "used_bytes": 12 * 1024**3,
        "quota_reset_at": "2026-12-24T01:00:00+08:00",
        "expire_at": "2027-11-24T01:00:00+08:00",
        "unlimited": False,
        "exceeded": False,
    }
    snap = build_snapshot(
        View(
            now=1_796_000_000.0,
            collector={"state": "running", "detail": None},
            beacon=state,
            rolling={},
            today={},
            rolling_threshold=200 * 1024**2,
            daily_threshold=1024**3,
            drill={"active": False},
            notice=None,
            last_tick=1_796_000_000.0,
        )
    )
    serialized = json.dumps(snap, ensure_ascii=False)
    for secret in ("secret-backend", "SECRET-DEVICE-ID", "SECRET-WARP-KEY", "secret-jwt-token", "secret-user"):
        assert secret not in serialized


def test_normalize_exe_and_include_list_dedup_and_exclude() -> None:
    assert normalize_exe(r'"C:\Program Files\Chrome.EXE"') == "chrome.exe"
    assert normalize_exe("/usr/local/bin/Foo.Exe") == "foo.exe"
    exes = parse_include_list(SENSITIVE_PREFS["flutter.per_app_proxy_include_list"])
    assert exes == ("chrome.exe", "gemini.exe")


def test_beacon_reader_half_write_preserves_previous_and_no_trailing_sleep(tmp_path: Path) -> None:
    path = tmp_path / "shared_preferences.json"
    path.write_text(json.dumps(SENSITIVE_PREFS), encoding="utf-8")
    sleeps: list[float] = []
    reader = BeaconReader(path, sleep=sleeps.append, clock=lambda: 1000.0, attempts=3)

    first = reader.read(BeaconState())
    assert first.quota is not None and first.quota["used_bytes"] == 12 * 1024**3
    assert sleeps == []

    # 模拟灯塔整文件重写导致的截断半写 JSON：退避重试后保留上次有效读数，绝不归零。
    path.write_text('{"flutter.ui_snapshot": "{truncated', encoding="utf-8")
    second = reader.read(first)
    assert second.error == "unreadable"
    assert second.quota == first.quota
    assert second.include_exes == first.include_exes
    # 3 次尝试仅在中间等待 2 次，末次失败不再无效 sleep。
    assert sleeps == [0.3, 0.6]


def test_load_config_autocreate_and_corrupt_fallback(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg = load_config(cfg_path)
    assert cfg == Config()
    assert cfg_path.is_file()

    # 损坏 JSON 时回退默认值，且不覆盖用户原文件。
    corrupt = "{broken json"
    cfg_path.write_text(corrupt, encoding="utf-8")
    cfg2 = load_config(cfg_path)
    assert cfg2 == Config()
    assert cfg_path.read_text(encoding="utf-8") == corrupt


def test_install_plugin_dry_run_writes_nothing(tmp_path: Path) -> None:
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "install_plugin.py"
    spec = importlib.util.spec_from_file_location("install_plugin_mod", script_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    src = tmp_path / "src_plugin"
    src.mkdir()
    for name in ("plugin.json", "main.js", "cover.png"):
        (src / name).write_bytes(b"ok")
    dest = tmp_path / "dest_plugin"

    planned = mod.install_plugin(src, dest, dry_run=True)
    assert len(planned) == 3
    assert not dest.exists()


def test_install_plugin_syncs_local_config_preserving_other_fields(tmp_path: Path) -> None:
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "install_plugin.py"
    spec = importlib.util.spec_from_file_location("install_plugin_sync_mod", script_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    src = tmp_path / "plugin"
    src.mkdir()
    manifest = {"id": "yuki.lighthouse-traffic", "name": "灯塔流量监控", "version": "1.0.1"}
    source_text = "module.exports = {}; // 新源码\n"
    (src / "plugin.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    (src / "main.js").write_text(source_text, encoding="utf-8")
    (src / "cover.png").write_bytes(b"png")

    plugins_root = tmp_path / "local-plugins"
    dest = plugins_root / "yuki.lighthouse-traffic"
    plugins_root.mkdir()
    local_config = plugins_root / "local-yuki.lighthouse-traffic.json"
    local_config.write_text(
        json.dumps(
            {
                "enabled": True,
                "source_grant": {"loopback": True},
                "cover": "data:image/png;base64,AAAA",
                "package": {"manifest": {"version": "1.0.0"}, "source": "旧源码"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    mod.install_plugin(src, dest)

    data = json.loads(local_config.read_text(encoding="utf-8"))
    assert data["package"]["manifest"] == manifest
    assert data["package"]["source"] == source_text
    assert data["enabled"] is True
    assert data["source_grant"] == {"loopback": True}
    assert data["cover"] == "data:image/png;base64,AAAA"
    assert (dest / "main.js").read_text(encoding="utf-8") == source_text
    assert local_config.read_text(encoding="utf-8").endswith("\n")
    assert not list(plugins_root.glob("local-yuki.lighthouse-traffic.json.*.tmp"))
