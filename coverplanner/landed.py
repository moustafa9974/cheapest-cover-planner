"""Landed cost: the deterministic cost of one ton delivered to an Egyptian port.

    FOB      = CBOT futures (USD/t) + origin premium
    CFR      = FOB + ocean freight
    CIF      = CFR x (1 + insurance %)
    Landed   = CIF + port & discharge + import duty % x CIF + bank/LC fee % x CIF
    EGP/t    = Landed x USD/EGP
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import pandas as pd

from .units import YM, covering_contract


@dataclass
class Landed:
    commodity: str
    origin: str
    arrival: YM
    contract: YM
    futures: float
    premium: float
    freight: float
    insurance: float
    port: float
    duty: float
    bank: float
    source: str = "placeholder"          # "placeholder" or "offer: <supplier>"
    max_cargoes: int | None = None       # cap from a supplier offer

    @property
    def fob(self) -> float:
        return self.futures + self.premium

    @property
    def total(self) -> float:
        return self.fob + self.freight + self.insurance + self.port + self.duty + self.bank

    def row(self) -> dict:
        d = asdict(self)
        d["arrival"] = self.arrival.label()
        d["contract"] = self.contract.label()
        d["fob"] = self.fob
        d["landed_usd_t"] = self.total
        return d


def landed_cost(commodity: str, origin: str, futures_usd_t: float, cfg: dict,
                arrival: YM, contract: YM, premium: float | None = None, freight: float | None = None,
                source: str = "placeholder", max_cargoes: int | None = None) -> Landed:
    c = cfg["costs"]
    if premium is None or freight is None:
        o = cfg["origins"][origin]
        premium = float(o["premium_usd_t"][commodity]) if premium is None else premium
        freight = float(o["freight_usd_t"]) if freight is None else freight
    cfr = futures_usd_t + premium + freight
    insurance = cfr * c["insurance_pct_of_cfr"] / 100
    cif = cfr + insurance
    return Landed(
        commodity=commodity, origin=origin, arrival=arrival, contract=contract,
        futures=futures_usd_t, premium=premium, freight=freight, insurance=insurance,
        port=float(c["port_and_discharge_usd_t"]),
        duty=cif * c["import_duty_pct"] / 100,
        bank=cif * c["bank_lc_fee_pct"] / 100,
        source=source, max_cargoes=max_cargoes,
    )


def is_available(commodity: str, origin: str, month: int, cfg: dict) -> bool:
    o = cfg["origins"][origin]
    return commodity in o["premium_usd_t"] and month in o["available_months"].get(commodity, [])


def carry_per_ton_month(landed_usd_t: float, cfg: dict) -> float:
    """Cost of holding one ton for one month: silo + interest on money tied up + shrink."""
    c = cfg["costs"]
    return (c["storage_usd_t_month"]
            + landed_usd_t * c["financing_rate_pct_year"] / 100 / 12
            + landed_usd_t * c["shrink_pct_month"] / 100)


def option_matrix(curves: dict[str, dict[YM, float]], cfg: dict, months: list[YM],
                  offers: list | None = None, offers_only: bool = False) -> list[Landed]:
    """Every available (commodity, origin, arrival month) option priced off today's curve.

    Supplier offers (coverplanner.offers.Offer) replace the placeholder for the same
    commodity/origin/month; with offers_only=True placeholders are dropped entirely."""
    offers = offers or []
    quoted = {(o.commodity, o.origin, o.arrival) for o in offers}
    out = []
    for com, ccfg in cfg["commodities"].items():
        curve = curves.get(com, {})
        for arr in months:
            k = covering_contract(arr, ccfg["contract_months"])
            if k not in curve:
                continue
            for of in offers:
                if of.commodity == com and of.arrival == arr:
                    out.append(landed_cost(com, of.origin, curve[k], cfg, arr, k, of.premium_usd_t,
                                           of.freight_usd_t, f"offer: {of.supplier or 'unnamed'}", of.max_cargoes))
            if offers_only:
                continue
            for origin in cfg["origins"]:
                if (com, origin, arr) not in quoted and is_available(com, origin, arr.month, cfg):
                    out.append(landed_cost(com, origin, curve[k], cfg, arr, k))
    return out


def options_frame(options: list[Landed], fx: float) -> pd.DataFrame:
    df = pd.DataFrame([o.row() for o in options])
    if not df.empty:
        df["landed_egp_t"] = df["landed_usd_t"] * fx
    return df
