from __future__ import annotations

import sys
from pathlib import Path

# Put src/ on the path so tests can `from control_plane import ...`
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
