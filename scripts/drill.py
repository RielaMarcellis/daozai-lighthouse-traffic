"""Zero-traffic drill: inject simulated usage into the running daemon.

python scripts/drill.py 4h 210MB      # inject 4h-window usage (red dot)
python scripts/drill.py day 1.05GB    # inject today usage (triggers the native notice)
python scripts/drill.py clear         # clear drill, back to real ledger
"""

from __future__ import annotations

import sys
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from lighthouse_traffic.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(["drill", *sys.argv[1:]]))
