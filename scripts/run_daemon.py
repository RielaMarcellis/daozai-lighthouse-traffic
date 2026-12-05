"""Run the lighthouse traffic daemon in the foreground (Ctrl+C to stop)."""

from __future__ import annotations

import sys
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from lighthouse_traffic.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(["run"]))
