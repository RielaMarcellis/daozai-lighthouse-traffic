"""Install the lighthouse traffic plugin files (yuki.lighthouse-traffic) into the Daozai local plugin dir.

Only copies plugin.json / main.js / cover.png; the only other file ever touched is the
sibling local-yuki.lighthouse-traffic.json, whose package.manifest / package.source are
refreshed in place when it exists.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Sequence

PLUGIN_ID = "yuki.lighthouse-traffic"
PLUGIN_FILES = ("plugin.json", "main.js", "cover.png")
LOCAL_CONFIG_NAME = f"local-{PLUGIN_ID}.json"
SNAPSHOT_URL = "http://127.0.0.1:18767/api/daozai/lighthouse/snapshot"


def default_dest_dir() -> Path:
    app_data = os.environ.get("APPDATA", "").strip()
    base = Path(app_data) if app_data else (Path.home() / "AppData" / "Roaming")
    return (base / "Daozai" / "local-plugins" / PLUGIN_ID).resolve()


def sync_local_config(source_dir: str | Path, dest_dir: str | Path) -> Path | None:
    """Refresh package.manifest / package.source in the sibling local-<id>.json, if present.

    Other fields (enabled / source_grant / cover ...) are preserved. The file is
    rewritten as UTF-8 via a same-directory temp file + os.replace (atomic on Windows).
    """
    source_dir, dest_dir = Path(source_dir), Path(dest_dir)
    config_path = dest_dir.parent / LOCAL_CONFIG_NAME
    if not config_path.is_file():
        return None
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法解析 {config_path}：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{config_path} 顶层不是 JSON 对象")
    package = data.setdefault("package", {})
    if not isinstance(package, dict):
        raise ValueError(f"{config_path} 的 package 字段不是 JSON 对象")
    package["manifest"] = json.loads((source_dir / "plugin.json").read_text(encoding="utf-8"))
    package["source"] = (source_dir / "main.js").read_text(encoding="utf-8")

    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=LOCAL_CONFIG_NAME + ".", suffix=".tmp", dir=config_path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload)
        os.replace(tmp_name, config_path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return config_path


def install_plugin(source_dir: str | Path, dest_dir: str | Path, *, dry_run: bool = False) -> list[Path]:
    """Copy PLUGIN_FILES from source_dir into dest_dir, failing fast if any is missing."""
    source_dir, dest_dir = Path(source_dir), Path(dest_dir)
    missing = [name for name in PLUGIN_FILES if not (source_dir / name).is_file()]
    if missing:
        raise FileNotFoundError(f"缺少插件文件：{', '.join(missing)}（目录：{source_dir}）")
    planned = [dest_dir / name for name in PLUGIN_FILES]
    if dry_run:
        return planned
    dest_dir.mkdir(parents=True, exist_ok=True)
    for name, dst in zip(PLUGIN_FILES, planned):
        shutil.copy2(source_dir / name, dst)
    sync_local_config(source_dir, dest_dir)
    return planned


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="安装岛仔灯塔流量插件 (yuki.lighthouse-traffic)")
    parser.add_argument("--dest", type=Path, default=None, help="目标插件目录（默认 %%APPDATA%%\\Daozai\\local-plugins）")
    parser.add_argument("--dry-run", action="store_true", help="仅校验源文件并打印目标路径，不写入任何文件")
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[1]
    source_dir = repo_root / "plugin"
    dest_dir = (args.dest or default_dest_dir()).resolve()
    try:
        targets = install_plugin(source_dir, dest_dir, dry_run=args.dry_run)
    except (OSError, ValueError) as exc:
        print(f"安装失败：{exc}")
        return 1

    if args.dry_run:
        print(f"[dry-run] 将复制 {len(targets)} 个插件文件至：{dest_dir}")
        for dst in targets:
            print(f"  - {dst.name}")
        return 0

    print(f"已复制 {len(targets)} 个插件文件至：{dest_dir}")
    local_config = dest_dir.parent / LOCAL_CONFIG_NAME
    if local_config.is_file():
        print(f"已同步 {local_config.name} 的 package.manifest / package.source")
    print("请在岛仔「设置 → 插件 → 开发者工具」选择该目录导入 plugin.json，")
    print(f"并在「已安装 → 授权数据源」填入：{SNAPSHOT_URL}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
