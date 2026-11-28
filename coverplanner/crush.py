"""Soybean crush margin: crush imported beans, or import meal and oil directly?

One ton of soybeans yields roughly 0.785 t meal + 0.19 t oil in a solvent plant
(CBOT's "board crush" convention is 44 lb meal + 11 lb oil per 60 lb bushel).

    Board crush ($/t beans)  = meal futures x 0.733 + oil futures x 0.183 - bean futures
    Plant margin ($/t beans) = meal import parity x meal yield
                             + oil import parity  x oil yield
                             - landed bean cost - processing cost

Import parity = what the same meal/oil would cost delivered to Egypt (futures +
premium + freight + insurance + port + fees). If the plant margin is positive,
crushing beans beats buying the products. Every input is lockable today.
"""
from __future__ import annotations

import pandas as pd

from .landed import option_matrix
from .units import YM, covering_contract, quote_to_usd_t


def import_parity(futures_usd_t: float, premium: float, freight: float, cfg: dict) -> float:
    c = cfg["costs"]
    cfr = futures_usd_t + premium + freight
    cif = cfr * (1 + c["insurance_pct_of_cfr"] / 100)
    return cif + c["port_and_discharge_usd_t"] + cif * (c["import_duty_pct"] + c["bank_lc_fee_pct"]) / 100


def crush_table(curves: dict[str, dict[YM, float]], cfg: dict, months: list[YM],
                offers: list | None = None, offers_only: bool = False, cargo_t: float = 50_000) -> pd.DataFrame:
    cr = cfg["crush"]
    prods = cr["products"]
    by, py_ = cr["board_yield"], cr["plant_yield"]
    beans = [o for o in option_matrix(curves, cfg, months, offers, offers_only) if o.commodity == "soybeans"]
    rows = []
    for m in months:
        month_beans = [o for o in beans if o.arrival == m]
        quotes = {}
        for p, pc in prods.items():
            k = covering_contract(m, pc["contract_months"])
            quotes[p] = curves.get(p, {}).get(k)
        if not month_beans or any(v is None for v in quotes.values()):
            continue
        bean = min(month_beans, key=lambda o: o.total)
        meal_par = import_parity(quotes["soymeal"], prods["soymeal"]["premium_usd_t"], prods["soymeal"]["freight_usd_t"], cfg)
        oil_par = import_parity(quotes["soyoil"], prods["soyoil"]["premium_usd_t"], prods["soyoil"]["freight_usd_t"], cfg)
        board = by["soymeal"] * quotes["soymeal"] + by["soyoil"] * quotes["soyoil"] - bean.futures
        product_value = py_["soymeal"] * meal_par + py_["soyoil"] * oil_par
        margin = product_value - bean.total - cr["processing_usd_t"]
        # meal cost if produced in-house, after selling the oil at import parity
        meal_via_crush = (bean.total + cr["processing_usd_t"] - py_["soyoil"] * oil_par) / py_["soymeal"]
        rows.append({
            "month": m.label(), "bean_origin": bean.origin, "bean_landed": bean.total,
            "meal_futures": quotes["soymeal"], "oil_futures": quotes["soyoil"],
            "meal_import_parity": meal_par, "oil_import_parity": oil_par,
            "board_crush": board, "product_value": product_value,
            "processing": cr["processing_usd_t"], "plant_margin": margin,
            "margin_per_cargo": margin * cargo_t,
            "meal_via_crush": meal_via_crush, "meal_saving_vs_import": meal_par - meal_via_crush,
            "decision": "Crush imported beans" if margin > 0 else "Import meal and oil directly",
        })
    return pd.DataFrame(rows)


def board_crush_history(history: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Weekly board crush ($/t beans) from front-month futures: context for today's margin."""
    by = cfg["crush"]["board_yield"]
    wide = history.pivot_table(index="date", columns="ticker", values="close")
    need = ["ZS=F", "ZM=F", "ZL=F"]
    if any(t not in wide.columns for t in need):
        return pd.DataFrame()
    w = wide[need].dropna()
    w = w[w.index.day_of_week == 4]
    out = pd.DataFrame(index=w.index)
    out["bean"] = w["ZS=F"].map(lambda v: quote_to_usd_t(v, "soybeans"))
    out["meal"] = w["ZM=F"].map(lambda v: quote_to_usd_t(v, "soymeal"))
    out["oil"] = w["ZL=F"].map(lambda v: quote_to_usd_t(v, "soyoil"))
    out["board_crush"] = by["soymeal"] * out["meal"] + by["soyoil"] * out["oil"] - out["bean"]
    return out.reset_index()
