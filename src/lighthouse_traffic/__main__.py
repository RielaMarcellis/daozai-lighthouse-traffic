"""命令行入口。

python -m lighthouse_traffic run                 # 启动守护进程（前台）
python -m lighthouse_traffic drill 4h 210MB      # 演练：注入 4 小时窗口流量
python -m lighthouse_traffic drill day 1.05GB    # 演练：注入当日流量并触发弹窗
python -m lighthouse_traffic drill clear         # 清空演练，恢复真实账本
"""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from .beacon import BeaconReader
from .collector_client import fetch_usage
from .config import COLLECTOR_PORT, beacon_prefs_path, data_dir, load_config
from .engine import Engine
from .ledger import LEDGER_NAME, Ledger
from .notice import NoticeClient
from .server import DRILL_PATH, make_server

TICK_SECONDS = 60
LOG_NAME = "daemon.log"
USAGE = "用法：run | drill <4h|day> <大小，如 210MB/1.05GB> | drill clear"
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _logger(path_dir: Path):
    path = path_dir / LOG_NAME

    def log(msg: str) -> None:
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n"
        try:
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass  # 日志失败不影响监控本身

    return log


def _loop(engine: Engine, log, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            engine.tick()
        except Exception as exc:  # 单次调度失败不能让守护进程退出
            log(f"调度异常：{type(exc).__name__}: {exc}")
        stop.wait(TICK_SECONDS)


def run() -> int:
    base = data_dir()
    base.mkdir(parents=True, exist_ok=True)
    log = _logger(base)
    cfg = load_config(base / "config.json")
    ledger = Ledger(base / LEDGER_NAME)
    engine = Engine(
        cfg,
        ledger,
        BeaconReader(beacon_prefs_path()),
        fetch=lambda: fetch_usage(COLLECTOR_PORT),
        notifier=NoticeClient(),
        log=log,
    )
    try:
        server = make_server(engine, cfg.port)
    except OSError as exc:
        msg = f"端口 127.0.0.1:{cfg.port} 不可用：{exc}"
        log(msg)
        print(msg, file=sys.stderr)
        ledger.close()
        return 1
    stop = threading.Event()
    threading.Thread(target=_loop, args=(engine, log, stop), daemon=True).start()
    log(f"守护进程启动，监听 127.0.0.1:{cfg.port}")
    print(f"灯塔流量守护进程已启动：127.0.0.1:{cfg.port}（Ctrl+C 退出）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
        ledger.close()
    return 0


def _drill(args: list[str]) -> int:
    if args == ["clear"]:
        body: dict[str, Any] = {"clear": True}
    elif len(args) == 2:
        body = {"window": args[0], "size": args[1]}
    else:
        print(USAGE, file=sys.stderr)
        return 2
    port = load_config(data_dir() / "config.json").port
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{DRILL_PATH}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with _OPENER.open(req, timeout=3) as resp:
            print(resp.read().decode("utf-8"))
        return 0
    except urllib.error.HTTPError as exc:
        print(exc.read().decode("utf-8", "replace"), file=sys.stderr)
        return 1
    except (OSError, urllib.error.URLError):
        print("守护进程未运行，请先执行 run", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args == ["run"]:
        return run()
    if args[0] == "drill":
        return _drill(args[1:])
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
