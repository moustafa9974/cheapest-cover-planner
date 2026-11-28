"""Cheapest Cover Planner: deterministic grain-import cost engine.

Every number this package produces comes from prices that can be locked on the
decision day (futures curve, quoted premiums/freight, known fees). Nothing here
forecasts where prices will go.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "assumptions.json"
DATA_DIR = ROOT / "data"


def load_config(path: Path = CONFIG_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)
