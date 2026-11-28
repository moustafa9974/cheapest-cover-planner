"""Fetch and cache market data (Yahoo Finance via yfinance).

- Live: today's CBOT forward curve for corn and soybeans + USD/EGP.
- History: every contract-month series Yahoo still serves (most expired
  contracts have been removed, which limits the backtest; see backtest.py).

Data is cached as CSV in data/ so the app works offline and runs are repeatable.
"""
from __future__ import annotations

import concurrent.futures as cf
import logging
import warnings
from datetime import date

import pandas as pd

from . import DATA_DIR, load_config
from .units import YM, contract_ticker, quote_to_usd_t

LIVE_CURVE = DATA_DIR / "live" / "curve.csv"
LIVE_FX = DATA_DIR / "live" / "fx.csv"
HISTORY = DATA_DIR / "history" / "prices.csv"

FRONT_TICKERS = {"corn": "ZC=F", "soybeans": "ZS=F", "soymeal": "ZM=F", "soyoil": "ZL=F"}


def _quiet():
    warnings.filterwarnings("ignore")
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)


def _history(ticker: str) -> pd.Series:
    import yfinance as yf
    try:
        h = yf.Ticker(ticker).history(period="max", auto_adjust=False)
    except Exception:
        return pd.Series(dtype=float, name=ticker)
    if h.empty:
        return pd.Series(dtype=float, name=ticker)
    s = h["Close"].copy()
    s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
    s.name = ticker
    return s.dropna()


def _contract_universe(cfg: dict, first: YM, last: YM) -> list[tuple[str, YM, str]]:
    out = []
    products = {**cfg["commodities"], **cfg.get("crush", {}).get("products", {})}
    for com, c in products.items():
        i = first
        while i <= last:
            if i.month in c["contract_months"]:
                out.append((com, i, contract_ticker(c["cbot_root"], i)))
            i = i.add(1)
    return out


def refresh_history(cfg: dict | None = None, first_year: int = 2022) -> pd.DataFrame:
    """Download all available contract histories + front-month + FX, save long CSV."""
    _quiet()
    cfg = cfg or load_config()
    today = YM.of(date.today())
    universe = _contract_universe(cfg, YM(first_year, 1), today.add(26))
    tickers = [t for *_, t in universe] + list(FRONT_TICKERS.values()) + [cfg["fx"]["ticker"]]
    with cf.ThreadPoolExecutor(8) as ex:
        series = list(ex.map(_history, tickers))
    frames = [s.rename("close").to_frame().assign(ticker=s.name) for s in series if len(s)]
    df = pd.concat(frames).rename_axis("date").reset_index()[["date", "ticker", "close"]]
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(HISTORY, index=False)
    return df


def build_live_curve(cfg: dict | None = None, history: pd.DataFrame | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """From the cached history, take the latest close of every still-trading contract."""
    cfg = cfg or load_config()
    history = history if history is not None else load_history()
    last_day = history["date"].max()
    today = YM.of(last_day.date())
    rows = []
    for com, cym, tk in _contract_universe(cfg, today, today.add(26)):
        s = history[history.ticker == tk]
        if s.empty:
            continue
        last = s.iloc[-1]
        if (last_day - last["date"]).days > 7:   # stale = expired/not trading
            continue
        rows.append({
            "commodity": com, "contract": f"{cym.year}-{cym.month:02d}", "ticker": tk,
            "price_quote": float(last["close"]),
            "price_usd_t": round(quote_to_usd_t(float(last["close"]), com), 2),
            "as_of": last["date"].date().isoformat(),
        })
    curve = pd.DataFrame(rows)
    fx_s = history[history.ticker == cfg["fx"]["ticker"]]
    fx = pd.DataFrame([{"pair": "USD/EGP", "rate": float(fx_s.iloc[-1]["close"]),
                        "as_of": fx_s.iloc[-1]["date"].date().isoformat()}])
    LIVE_CURVE.parent.mkdir(parents=True, exist_ok=True)
    curve.to_csv(LIVE_CURVE, index=False)
    fx.to_csv(LIVE_FX, index=False)
    return curve, fx


def load_history() -> pd.DataFrame:
    df = pd.read_csv(HISTORY, parse_dates=["date"])
    return df.sort_values(["ticker", "date"]).reset_index(drop=True)


def load_live() -> tuple[pd.DataFrame, float, str]:
    curve = pd.read_csv(LIVE_CURVE)
    fx = pd.read_csv(LIVE_FX)
    return curve, float(fx.rate.iloc[0]), str(fx.as_of.iloc[0])


def curve_dict(curve: pd.DataFrame) -> dict[str, dict[YM, float]]:
    """{commodity: {contract YM: USD/t}}"""
    out: dict[str, dict[YM, float]] = {}
    for r in curve.itertuples():
        y, m = map(int, r.contract.split("-"))
        out.setdefault(r.commodity, {})[YM(y, m)] = float(r.price_usd_t)
    return out
