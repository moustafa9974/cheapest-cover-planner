"""Daily snapshot, change detection and the morning message.

A snapshot captures what the engine recommends today. Comparing it with
yesterday's snapshot gives alerts that only fire when a decision changes:

- the cheapest origin for a month changed
- buy-now-and-store vs lock-forward flipped
- crush-or-import flipped
- a futures price or USD/EGP moved more than the threshold
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd

from . import DATA_DIR
from .crush import crush_table
from .landed import option_matrix
from .optimizer import PlanInputs, baseline, carry_decisions, optimise
from .units import YM

STATE = DATA_DIR / "state" / "last_snapshot.json"
ALERT_DIR = DATA_DIR / "alerts"


def snapshot(curve: pd.DataFrame, curves: dict, fx: float, cfg: dict,
             offers: list | None = None, offers_only: bool = False) -> dict:
    as_of = str(curve.as_of.max())
    start = YM.of(pd.Timestamp(as_of).date()).add(1)
    inp = PlanInputs.from_config(cfg, start)
    months = inp.month_list()
    plan = optimise(curves, cfg, inp, fx, offers=offers, offers_only=offers_only)
    sharp = baseline(curves, cfg, inp, fx, cheapest=True, offers=offers, offers_only=offers_only)
    opts = option_matrix(curves, cfg, months, offers, offers_only)
    cheapest = {}
    for o in opts:
        key = f"{o.commodity}|{o.arrival.label()}"
        if key not in cheapest or o.total < cheapest[key]["landed"]:
            cheapest[key] = {"origin": o.origin, "landed": round(o.total, 2)}
    # gap to the runner-up, so alerts can say how decisive the choice is
    for key, v in cheapest.items():
        com, m = key.split("|")
        others = sorted(o.total for o in opts if o.commodity == com and o.arrival.label() == m and o.origin != v["origin"])
        v["gap_to_next"] = round(others[0] - v["landed"], 2) if others else None
    cd = carry_decisions(curves, cfg, months, offers, offers_only)
    cr = crush_table(curves, cfg, months, offers, offers_only, inp.cargo_t)
    fronts = {}
    for com in list(cfg["commodities"]) + list(cfg.get("crush", {}).get("products", {})):
        sub = curve[curve.commodity == com].sort_values("contract")
        if not sub.empty:
            fronts[com] = {"contract": sub.iloc[0].contract, "usd_t": float(sub.iloc[0].price_usd_t)}
    return {
        "as_of": as_of, "fx": fx, "months": [m.label() for m in months], "fronts": fronts,
        "plan_status": plan.status,
        "plan_cost_usd": plan.cost.get("net_cost_usd"),
        "saving_vs_sharp_usd": (sharp.cost["net_cost_usd"] - plan.cost["net_cost_usd"]) if plan.cost else None,
        "purchases": [] if plan.purchases.empty else [
            {"arrival": r.arrival, "commodity": r.commodity, "origin": r.origin, "cargoes": int(r.cargoes),
             "landed": round(float(r.landed_usd_t), 2)} for r in plan.purchases.itertuples()],
        "cheapest": cheapest,
        "carry": {f"{r.commodity}|{r.need_month}": {"decision": r.decision, "saving": round(float(r.saving_usd_t), 2)}
                  for r in cd.itertuples()},
        "crush": {r.month: {"decision": r.decision, "margin": round(float(r.plant_margin), 2)} for r in cr.itertuples()},
        "offers_used": len(offers or []),
    }


def diff(prev: dict | None, cur: dict, cfg: dict) -> list[str]:
    if not prev:
        return ["First run: today's recommendations are saved as the baseline for tomorrow's comparison."]
    th = cfg.get("alerts", {})
    move = float(th.get("price_move_pct", 2.0))
    alerts = []
    for com, f in cur["fronts"].items():
        p = prev.get("fronts", {}).get(com)
        if p and p["usd_t"]:
            ch = (f["usd_t"] / p["usd_t"] - 1) * 100
            if abs(ch) >= move:
                alerts.append(f"{com.title()} futures {'up' if ch > 0 else 'down'} {abs(ch):.1f}% "
                              f"to ${f['usd_t']:,.1f}/t since {prev['as_of']}.")
    if prev.get("fx"):
        ch = (cur["fx"] / prev["fx"] - 1) * 100
        if abs(ch) >= move:
            alerts.append(f"USD/EGP moved {ch:+.1f}% to {cur['fx']:.2f}.")
    for key, v in cur["cheapest"].items():
        p = prev.get("cheapest", {}).get(key)
        if p and p["origin"] != v["origin"]:
            com, m = key.split("|")
            gap = f", ${v['gap_to_next']:.1f}/t ahead of the next" if v.get("gap_to_next") is not None else ""
            alerts.append(f"{m} {com}: cheapest origin is now {v['origin']} (was {p['origin']}) at ${v['landed']:,.1f}/t{gap}.")
    for key, v in cur["carry"].items():
        p = prev.get("carry", {}).get(key)
        if p and p["decision"] != v["decision"]:
            com, m = key.split("|")
            alerts.append(f"{m} {com}: decision flipped to '{v['decision']}' (saves ${v['saving']:.1f}/t).")
    for m, v in cur["crush"].items():
        p = prev.get("crush", {}).get(m)
        if p and p["decision"] != v["decision"]:
            alerts.append(f"{m}: crush decision flipped to '{v['decision']}' (plant margin ${v['margin']:.1f}/t).")
    return alerts


def message(cur: dict, alerts: list[str]) -> str:
    """Plain-text morning brief (works in Telegram, WhatsApp, email)."""
    lines = [f"Cover Planner - morning brief ({cur['as_of']})", ""]
    if alerts:
        lines.append("WHAT CHANGED")
        lines += [f"- {a}" for a in alerts]
    else:
        lines.append("No decision changed since the last run.")
    lines += ["", "MARKET"]
    for com, f in cur["fronts"].items():
        lines.append(f"- {com.title()} {f['contract']}: ${f['usd_t']:,.1f}/t")
    lines.append(f"- USD/EGP: {cur['fx']:.2f}")
    if cur["purchases"]:
        lines += ["", "LOCK TODAY (next 2 months)"]
        first_two = cur["months"][:2]
        for p in cur["purchases"]:
            if p["arrival"] in first_two:
                lines.append(f"- {p['arrival']}: {p['cargoes']} x {p['commodity']} from {p['origin']} at ${p['landed']:,.1f}/t")
    if cur["crush"]:
        m0 = cur["months"][0]
        c0 = cur["crush"].get(m0)
        if c0:
            lines += ["", f"CRUSH ({m0}): {c0['decision']}, plant margin ${c0['margin']:,.1f}/t"]
    if cur.get("offers_used"):
        lines.append(f"Based on {cur['offers_used']} supplier offer(s).")
    else:
        lines.append("Premiums/freight are placeholders until supplier offers are uploaded.")
    return "\n".join(lines)


def load_previous(path: Path = STATE) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def save(cur: dict, text: str, path: Path = STATE) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cur, indent=2, default=str), encoding="utf-8")
    ALERT_DIR.mkdir(parents=True, exist_ok=True)
    out = ALERT_DIR / f"{date.today().isoformat()}.txt"
    out.write_text(text, encoding="utf-8")
    return out
