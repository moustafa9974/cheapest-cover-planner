"""Download fresh market data into data/ (run daily, e.g. with Task Scheduler).

    .venv\\Scripts\\python scripts\\refresh_data.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from coverplanner.data import build_live_curve, refresh_history  # noqa: E402

if __name__ == "__main__":
    hist = refresh_history()
    print(f"history: {len(hist):,} rows, {hist.ticker.nunique()} series")
    curve, fx = build_live_curve(history=hist)
    print(curve.to_string(index=False))
    print(fx.to_string(index=False))
