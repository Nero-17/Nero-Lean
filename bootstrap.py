"""Resolve packaged modules independently of the project working directory."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
MODULES = json.loads((ROOT / "Core/modules.json").read_text())
sys.path[:0] = [str(ROOT / p) for p in MODULES]
