"""``python -m dimension_service`` 入口（委托至 CLI）。"""

from __future__ import annotations

import sys
from pathlib import Path

_PKG_ROOT = Path(__file__).resolve().parent.parent
_PKG_ROOT_STR = str(_PKG_ROOT)
if _PKG_ROOT_STR not in sys.path:
    sys.path.insert(0, _PKG_ROOT_STR)

from dimension_service.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
