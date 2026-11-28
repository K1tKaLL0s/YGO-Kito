"""Thin re-export shim to the standalone v1.3.2 axis_cognition module."""
from pathlib import Path
import sys

_SRC = Path(__file__).resolve().parents[3] / "axis_cognition" / "src"
if _SRC.exists() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from axis_cognition import *  # noqa: F401,F403,E402
