"""Historical check of the buy-now-or-lock rule, using only prices known on each day.

For every past Friday d and every later contract month K quoted that day:
    store  = landed(front contract on d) + carry x months until K
    lock   = landed(contract K on d)
    rule   = the cheaper of the two

Both options are priced and lockable ON day d, so there is no hindsight: the
saving the rule shows on day d is the saving it would have locked in (before any
changes in origin premium, freight or FX, which are held fixed here).

The rule can, by construction, never lose to either fixed habit ("always buy now
and store" / "always lock forward"). The backtest measures HOW MUCH each habit
left on the table and how often it was the wrong habit.

Data limit: Yahoo Finance has removed most expired contracts, so only the
contract months still served give decision points. The coverage is reported.
"""
from __future__ import annotations

from datetime import date

import pandas as pd

from .data import FRONT_TICKERS
from .landed import carry_per_ton_month, landed_cost
from .units import YM, cents_bu_to_usd_t, contract_ticker, front_contract


def run(history: pd.DataFrame, cfg: dict, origin: str = "US Gulf",
        min_months: int = 1, max_months: int = 9, cargo_t: float | None = None) -> pd.DataFrame:
    cargo_t = cargo_t or cfg["operations"]["cargo_size_t"]
    wide = history.pivot_table(index="date", columns="ticker", values="close")
    fx = wide.get(cfg["fx"]["ticker"])
    fridays = wide.index[wide.index.day_of_week == 4]
    rows = []
    for com, ccfg in cfg["commodities"].items():
        root, cms = ccfg["cbot_root"], ccfg["contract_months"]
        listed = [t for t in wide.columns if t.startswith(root) and t.endswith(".CBT")]
        for d in fridays:
            dd: date = d.date()
            front = front_contract(dd, cms)
            ft = contract_ticker(root, front)
            fp = wide.at[d, ft] if ft in wide.columns else float("nan")
            if pd.isna(fp) and YM.of(dd).month not in cms:      # safe to use continuous front
                fp = wide.at[d, FRONT_TICKERS[com]] if FRONT_TICKERS[com] in wide.columns else float("nan")
            if pd.isna(fp):
                continue
            store_base = landed_cost(com, origin, cents_bu_to_usd_t(fp, com), cfg, front, front).total
            carry_m = carry_per_ton_month(store_base, cfg)
            for tk in listed:
                kp = wide.at[d, tk]
                if pd.isna(kp):
                    continue
                code, yy = tk[2], int(tk[3:5])
                k = YM(2000 + yy, "FGHJKMNQUVXZ".index(code) + 1)
                months = k - front
                if not (min_months <= months <= max_months):
                    continue
                lock = landed_cost(com, origin, cents_bu_to_usd_t(kp, com), cfg, k, k).total
                store = store_base + carry_m * months
                rule = min(store, lock)
                rows.append({
                    "date": d, "commodity": com, "front": front.label(), "target": k.label(),
                    "months": months, "store_usd_t": store, "lock_usd_t": lock,
                    "spread_usd_t": lock - store_base, "carry_usd_t": carry_m * months,
                    "pct_of_full_carry": (lock - store_base) / (carry_m * months) * 100,
                    "choice": "Buy now & store" if store < lock else "Lock forward",
                    "saving_vs_store_usd_t": store - rule, "saving_vs_lock_usd_t": lock - rule,
                    "usd_egp": float(fx.at[d]) if fx is not None and not pd.isna(fx.at[d]) else float("nan"),
                })
    df = pd.DataFrame(rows)
    if not df.empty:
        df["saving_vs_store_per_cargo_usd"] = df["saving_vs_store_usd_t"] * cargo_t
        df["saving_vs_lock_per_cargo_usd"] = df["saving_vs_lock_usd_t"] * cargo_t
        df["saving_vs_store_per_cargo_egp"] = df["saving_vs_store_per_cargo_usd"] * df["usd_egp"]
        df["saving_vs_lock_per_cargo_egp"] = df["saving_vs_lock_per_cargo_usd"] * df["usd_egp"]
    return df


def summary(bt: pd.DataFrame) -> pd.DataFrame:
    if bt.empty:
        return pd.DataFrame()
    g = bt.groupby("commodity")
    return pd.DataFrame({
        "decisions": g.size(),
        "first_day": g["date"].min().dt.date,
        "last_day": g["date"].max().dt.date,
        "avg_pct_of_full_carry": g["pct_of_full_carry"].mean(),
        "max_pct_of_full_carry": g["pct_of_full_carry"].max(),
        "pct_store_wins": g["choice"].apply(lambda s: (s == "Buy now & store").mean() * 100),
        "avg_saving_vs_always_store_usd_t": g["saving_vs_store_usd_t"].mean(),
        "avg_saving_vs_always_lock_usd_t": g["saving_vs_lock_usd_t"].mean(),
        "avg_saving_vs_store_per_cargo_usd": g["saving_vs_store_per_cargo_usd"].mean(),
        "avg_saving_vs_lock_per_cargo_usd": g["saving_vs_lock_per_cargo_usd"].mean(),
    })
