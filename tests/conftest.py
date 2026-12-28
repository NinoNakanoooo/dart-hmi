"""让 `pytest` 在未安装本包时也能导入 dart_hmi（CI 与本地一致）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
