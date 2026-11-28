"""Supplier offers: replace placeholder premiums/freight with real quotes.

Procurement fills one row per offer received (Excel or CSV):

    commodity | origin | arrival_month | premium_usd_t | freight_usd_t | max_cargoes | supplier | valid_until

- commodity:      corn or soybeans
- arrival_month:  YYYY-MM (month the cargo arrives in Egypt)
- premium_usd_t:  FOB premium over CBOT futures, USD per metric ton
- freight_usd_t:  ocean freight to the Egyptian port, USD per metric ton
- max_cargoes:    optional cap on how many cargoes this offer covers
- supplier, valid_until: optional, for the audit trail

Rows that fail validation are reported with the reason; good rows are kept.
"""
from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import date

import pandas as pd

from .units import YM

COLUMNS = ["commodity", "origin", "arrival_month", "premium_usd_t", "freight_usd_t",
           "max_cargoes", "supplier", "valid_until"]
REQUIRED = ["commodity", "origin", "arrival_month", "premium_usd_t", "freight_usd_t"]
ALIASES = {"product": "commodity", "month": "arrival_month", "arrival": "arrival_month",
           "premium": "premium_usd_t", "freight": "freight_usd_t", "cargoes": "max_cargoes",
           "max cargoes": "max_cargoes", "valid until": "valid_until"}


@dataclass(frozen=True)
class Offer:
    commodity: str
    origin: str
    arrival: YM
    premium_usd_t: float
    freight_usd_t: float
    max_cargoes: int | None = None
    supplier: str = ""
    valid_until: str = ""


def template(start: YM, cfg: dict) -> pd.DataFrame:
    """Example sheet pre-filled with the placeholder values, ready to overwrite."""
    rows = []
    for k in range(3):
        m = start.add(k)
        for origin, o in cfg["origins"].items():
            for com in cfg["commodities"]:
                if com in o["premium_usd_t"] and m.month in o["available_months"].get(com, []):
                    rows.append({"commodity": com, "origin": origin, "arrival_month": f"{m.year}-{m.month:02d}",
                                 "premium_usd_t": o["premium_usd_t"][com], "freight_usd_t": o["freight_usd_t"],
                                 "max_cargoes": 2, "supplier": "Example Trading Co.", "valid_until": ""})
    return pd.DataFrame(rows, columns=COLUMNS)


def template_xlsx(start: YM, cfg: dict) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        template(start, cfg).to_excel(xw, index=False, sheet_name="Offers")
        pd.DataFrame({"field": COLUMNS, "meaning": [
            "corn or soybeans", "origin name, e.g. US Gulf, Brazil, Argentina, Black Sea",
            "arrival month in Egypt, YYYY-MM", "FOB premium over CBOT, USD/t",
            "ocean freight to Egypt, USD/t", "optional: most cargoes this offer covers",
            "optional: supplier name", "optional: offer expiry date, YYYY-MM-DD"]}
        ).to_excel(xw, index=False, sheet_name="Instructions")
    return buf.getvalue()


def read_file(name: str, data: bytes) -> pd.DataFrame:
    if name.lower().endswith((".xlsx", ".xlsm", ".xls")):
        return pd.read_excel(io.BytesIO(data), sheet_name=0)
    return pd.read_csv(io.BytesIO(data))


def _parse_month(v) -> YM:
    if isinstance(v, (pd.Timestamp, date)):
        return YM(v.year, v.month)
    s = str(v).strip()
    ts = pd.to_datetime(s if len(s) > 7 else s + "-01", errors="raise")
    return YM(ts.year, ts.month)


def parse(df: pd.DataFrame, cfg: dict, today: date | None = None) -> tuple[list[Offer], list[str]]:
    """Validate an offers table. Returns (good offers, error messages)."""
    today = today or date.today()
    df = df.rename(columns=lambda c: ALIASES.get(str(c).strip().lower(), str(c).strip().lower()))
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        return [], [f"Missing column(s): {', '.join(missing)}. Expected: {', '.join(REQUIRED)}."]
    offers, errors = [], []
    for i, r in df.iterrows():
        line = i + 2  # spreadsheet row number (header is row 1)
        if all(pd.isna(r.get(c)) or str(r.get(c)).strip() == "" for c in REQUIRED):
            continue
        try:
            com = str(r["commodity"]).strip().lower()
            if com in ("soy", "soybean", "soya"):
                com = "soybeans"
            if com not in cfg["commodities"]:
                raise ValueError(f"commodity '{r['commodity']}' must be one of {', '.join(cfg['commodities'])}")
            origin = str(r["origin"]).strip()
            if not origin or origin.lower() == "nan":
                raise ValueError("origin is empty")
            arr = _parse_month(r["arrival_month"])
            prem, frt = float(r["premium_usd_t"]), float(r["freight_usd_t"])
            if not (-100 <= prem <= 300):
                raise ValueError(f"premium {prem} looks wrong (expected -100..300 USD/t)")
            if not (0 <= frt <= 200):
                raise ValueError(f"freight {frt} looks wrong (expected 0..200 USD/t)")
            mc = r.get("max_cargoes")
            mc = None if mc is None or pd.isna(mc) or str(mc).strip() == "" else int(float(mc))
            if mc is not None and mc < 0:
                raise ValueError("max_cargoes cannot be negative")
            vu = r.get("valid_until")
            vu = "" if vu is None or pd.isna(vu) or str(vu).strip() in ("", "NaT") else str(pd.to_datetime(vu).date())
            if vu and date.fromisoformat(vu) < today:
                raise ValueError(f"offer expired on {vu}")
            sup = r.get("supplier")
            offers.append(Offer(com, origin, arr, prem, frt, mc,
                                "" if sup is None or pd.isna(sup) else str(sup).strip(), vu))
        except Exception as e:  # noqa: BLE001 - report every bad row, keep going
            errors.append(f"Row {line}: {e}")
    return offers, errors


def to_frame(offers: list[Offer]) -> pd.DataFrame:
    return pd.DataFrame([{"commodity": o.commodity, "origin": o.origin, "arrival": o.arrival.label(),
                          "premium_usd_t": o.premium_usd_t, "freight_usd_t": o.freight_usd_t,
                          "max_cargoes": o.max_cargoes, "supplier": o.supplier, "valid_until": o.valid_until}
                         for o in offers])
