r"""Start the lighthouse traffic daemon without a console window (double-click or run with pythonw).

Logs go to %LOCALAPPDATA%\daozai-lighthouse-traffic\daemon.log; run run_daemon.py to see output in a console.
"""

from __future__ import annotations

import socket
import sys
import traceback
from datetime import datetime
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from lighthouse_traffic.__main__ import LOG_NAME, main  # noqa: E402
from lighthouse_traffic.config import data_dir, load_config  # noqa: E402


def _is_port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _append_log(msg: str) -> None:
    try:
        base = data_dir()
        base.mkdir(parents=True, exist_ok=True)
        with (base / LOG_NAME).open("a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except OSError:
        pass


if __name__ == "__main__":
    try:
        cfg = load_config(data_dir() / "config.json")
        if _is_port_open(cfg.port):
            _append_log(f"start_daemon.pyw 检测到 127.0.0.1:{cfg.port} 已在运行，跳过重复启动")
            raise SystemExit(0)
        raise SystemExit(main(["run"]))
    except SystemExit:
        raise
    except Exception:
        _append_log("start_daemon.pyw 启动异常：\n" + traceback.format_exc())
        raise SystemExit(1)
