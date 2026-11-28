"""Unit conversions and CBOT contract-month helpers."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

# Bushels per metric ton (USDA standard weights: corn 56 lb/bu, soybeans 60 lb/bu)
BU_PER_TON = {
    "corn": 1_000 / 25.40117272,      # 39.3679
    "soybeans": 1_000 / 27.21554215,  # 36.7437
}

MONTH_CODES = {1: "F", 2: "G", 3: "H", 4: "J", 5: "K", 6: "M",
               7: "N", 8: "Q", 9: "U", 10: "V", 11: "X", 12: "Z"}


SHORT_TONS_PER_TON = 1.1023113
LB_PER_TON = 2204.62262


def cents_bu_to_usd_t(cents_per_bu: float, commodity: str) -> float:
    """CBOT quote (US cents per bushel) -> USD per metric ton."""
    return cents_per_bu * BU_PER_TON[commodity] / 100.0


def quote_to_usd_t(price: float, product: str) -> float:
    """Any CBOT quote used here -> USD per metric ton.
    corn/soybeans: cents/bu · soymeal: USD/short ton · soyoil: cents/lb."""
    if product == "soymeal":
        return price * SHORT_TONS_PER_TON
    if product == "soyoil":
        return price * LB_PER_TON / 100.0
    return cents_bu_to_usd_t(price, product)


@dataclass(frozen=True, order=True)
class YM:
    """A calendar month (year, month)."""
    year: int
    month: int

    @staticmethod
    def of(d: date) -> "YM":
        return YM(d.year, d.month)

    def index(self) -> int:
        return self.year * 12 + (self.month - 1)

    @staticmethod
    def from_index(i: int) -> "YM":
        return YM(i // 12, i % 12 + 1)

    def add(self, n: int) -> "YM":
        return YM.from_index(self.index() + n)

    def __sub__(self, other: "YM") -> int:
        return self.index() - other.index()

    def label(self) -> str:
        return date(self.year, self.month, 1).strftime("%b %Y")


def contract_ticker(root: str, ym: YM) -> str:
    """e.g. ('ZC', YM(2027, 3)) -> 'ZCH27.CBT' (Yahoo Finance symbol)."""
    return f"{root}{MONTH_CODES[ym.month]}{ym.year % 100:02d}.CBT"


def covering_contract(arrival: YM, contract_months: list[int]) -> YM:
    """The futures contract a cargo arriving in `arrival` is priced against:
    the first listed contract month at or after the arrival month."""
    for k in range(13):
        ym = arrival.add(k)
        if ym.month in contract_months:
            return ym
    raise ValueError("no contract month found")


def front_contract(on: date, contract_months: list[int]) -> YM:
    """The nearby contract on a given day. CBOT grain contracts stop trading
    the business day before the 15th of the contract month, so from the 14th
    onward the market has rolled to the next listed month."""
    ym = YM.of(on)
    if ym.month in contract_months and on.day >= 14:
        ym = ym.add(1)
    return covering_contract(ym, contract_months)
