"""Morning run: refresh prices, rerun the engine, detect changes, send the brief.

    .venv\\Scripts\\python scripts\\daily_run.py              # refresh + send (if Telegram is set up)
    .venv\\Scripts\\python scripts\\daily_run.py --dry-run    # print the message, send nothing
    .venv\\Scripts\\python scripts\\daily_run.py --no-refresh # use cached prices

Supplier offers: if data/offers/latest.xlsx (or .csv) exists, it is used.
Schedule it with Windows Task Scheduler (see README).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from coverplanner import DATA_DIR, alerts, load_config, notify, offers  # noqa: E402
from coverplanner.data import build_live_curve, curve_dict, load_live, refresh_history  # noqa: E402


def load_offers(cfg):
    for name in ("latest.xlsx", "latest.csv"):
        p = DATA_DIR / "offers" / name
        if p.exists():
            good, errs = offers.parse(offers.read_file(p.name, p.read_bytes()), cfg)
            for e in errs:
                print(f"offer skipped - {e}")
            return good
    return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="print the message only")
    ap.add_argument("--no-refresh", action="store_true", help="skip downloading prices")
    a = ap.parse_args()
    cfg = load_config()
    if not a.no_refresh:
        build_live_curve(cfg, refresh_history(cfg))
    curve, fx, _ = load_live()
    offs = load_offers(cfg)
    cur = alerts.snapshot(curve, curve_dict(curve), fx, cfg, offers=offs)
    found = alerts.diff(alerts.load_previous(), cur, cfg)
    text = alerts.message(cur, found)
    print(text)
    if a.dry_run:
        return
    path = alerts.save(cur, text)
    print(f"\nsaved {path}")
    if notify.configured():
        notify.send(text)
        print("sent to Telegram")
    else:
        print("Telegram not configured (set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID); message saved only.")


if __name__ == "__main__":
    main()
