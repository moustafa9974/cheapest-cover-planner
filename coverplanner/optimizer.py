"""Cheapest cover plan: a mixed-integer linear program (MILP).

Decision: how many cargoes of each (commodity, origin, arrival month) to lock today.

Minimise
    sum(cargoes x cargo size x landed cost)            purchases
  + sum(end-of-month stock x carry cost per ton-month) storage + interest + shrink
  - sum(extra closing stock x replacement cost)        stock left over still has value

Subject to, for every commodity c and month t:
    stock[t] = stock[t-1] + arrivals[t] - demand[t]        (stock balance)
    stock[t] >= safety stock                               (never run short)
    sum_c (stock[t-1] + arrivals[t]) <= silo capacity      (room when ships unload)
    cargoes arriving in month t <= port limit
    closing stock <= safety stock + one cargo              (no speculative hoarding)
and origins can only be used in their shipping season.

Same inputs -> same plan, every time. The only uncertain leg left is USD/EGP,
which is shown as scenarios, not predicted.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd
import pulp

from .landed import Landed, carry_per_ton_month, option_matrix
from .units import YM


@dataclass
class PlanInputs:
    start: YM                                  # first arrival month
    months: int
    demand: dict[str, list[float]]             # commodity -> tons per month
    opening: dict[str, float]
    safety: dict[str, float]
    cargo_t: float
    silo_t: float
    max_cargoes: int

    def month_list(self) -> list[YM]:
        return [self.start.add(i) for i in range(self.months)]

    @staticmethod
    def from_config(cfg: dict, start: YM, overrides: dict | None = None) -> "PlanInputs":
        op = {**cfg["operations"], **(overrides or {})}
        n = int(op["planning_months"])
        dem = {c: (v if isinstance(v, list) else [float(v)] * n)
               for c, v in op["monthly_demand_t"].items()}
        return PlanInputs(start=start, months=n, demand=dem,
                          opening=dict(op["opening_stock_t"]), safety=dict(op["min_closing_stock_t"]),
                          cargo_t=float(op["cargo_size_t"]), silo_t=float(op["silo_capacity_t"]),
                          max_cargoes=int(op["max_cargoes_per_month"]))


@dataclass
class PlanResult:
    status: str
    purchases: pd.DataFrame            # one row per (option) with cargoes > 0
    stock: pd.DataFrame                # commodity x month stock path
    cost: dict                         # breakdown in USD
    options: list[Landed] = field(repr=False, default_factory=list)


def _carry_rates(options: list[Landed], cfg: dict) -> dict[str, float]:
    rates = {}
    for c in cfg["commodities"]:
        prices = [o.total for o in options if o.commodity == c]
        rates[c] = carry_per_ton_month(sum(prices) / len(prices), cfg) if prices else 0.0
    return rates


def _replacement(options: list[Landed], c: str, last: YM) -> float:
    p = [o.total for o in options if o.commodity == c and o.arrival == last]
    return min(p) if p else 0.0


def _evaluate(cargoes: dict[int, int], options: list[Landed], inp: PlanInputs, cfg: dict,
              carry: dict[str, float]) -> tuple[pd.DataFrame, dict]:
    """Cost + stock path of any plan (used for both the optimum and the baseline)."""
    months = inp.month_list()
    rows, purchase, carry_cost, credit = [], 0.0, 0.0, 0.0
    for c in cfg["commodities"]:
        s = inp.opening[c]
        for t, m in enumerate(months):
            arr = sum(n * inp.cargo_t for i, n in cargoes.items()
                      if options[i].commodity == c and options[i].arrival == m)
            before = s + arr
            s = before - inp.demand[c][t]
            rows.append({"commodity": c, "month": m.label(), "t": t, "arrivals_t": arr,
                         "peak_t": before, "demand_t": inp.demand[c][t], "closing_t": s})
            carry_cost += max(s, 0) * carry[c]
        credit += max(s - inp.safety[c], 0) * _replacement(options, c, months[-1])
    for i, n in cargoes.items():
        purchase += n * inp.cargo_t * options[i].total
    consumed = sum(sum(v) for v in inp.demand.values())
    total = purchase + carry_cost - credit
    return pd.DataFrame(rows), {
        "purchases_usd": purchase, "carry_usd": carry_cost, "closing_stock_credit_usd": credit,
        "net_cost_usd": total, "tons_consumed": consumed, "net_usd_per_ton": total / consumed,
    }


def _purchase_frame(cargoes: dict[int, int], options: list[Landed], inp: PlanInputs, fx: float) -> pd.DataFrame:
    rows = []
    for i, n in sorted(cargoes.items(), key=lambda kv: (options[kv[0]].arrival, options[kv[0]].commodity)):
        if n <= 0:
            continue
        o = options[i]
        rows.append({"arrival": o.arrival.label(), "arrival_ym": o.arrival, "commodity": o.commodity,
                     "origin": o.origin, "cargoes": n, "tons": n * inp.cargo_t,
                     "priced_off": o.contract.label(), "futures_usd_t": o.futures,
                     "premium_usd_t": o.premium, "freight_usd_t": o.freight,
                     "landed_usd_t": o.total, "landed_egp_t": o.total * fx,
                     "value_usd": n * inp.cargo_t * o.total, "source": o.source})
    return pd.DataFrame(rows)


def optimise(curves: dict[str, dict[YM, float]], cfg: dict, inp: PlanInputs, fx: float,
             time_limit: int = 30, offers: list | None = None, offers_only: bool = False) -> PlanResult:
    months = inp.month_list()
    options = option_matrix(curves, cfg, months, offers, offers_only)
    if not options:
        return PlanResult("No options", pd.DataFrame(), pd.DataFrame(), {}, options)
    carry = _carry_rates(options, cfg)
    S = inp.cargo_t
    prob = pulp.LpProblem("cheapest_cover", pulp.LpMinimize)
    x = {i: pulp.LpVariable(f"x{i}", lowBound=0, cat="Integer",
                            upBound=inp.max_cargoes if o.max_cargoes is None else min(inp.max_cargoes, o.max_cargoes))
         for i, o in enumerate(options)}
    stock = {(c, t): pulp.LpVariable(f"s_{c}_{t}", lowBound=inp.safety[c])
             for c in cfg["commodities"] for t in range(len(months))}
    extra = {c: pulp.LpVariable(f"extra_{c}", lowBound=0, upBound=S) for c in cfg["commodities"]}

    def arrivals(c, t):
        return pulp.lpSum(S * x[i] for i, o in enumerate(options)
                          if o.commodity == c and o.arrival == months[t])

    for c in cfg["commodities"]:
        for t in range(len(months)):
            prev = inp.opening[c] if t == 0 else stock[(c, t - 1)]
            prob += stock[(c, t)] == prev + arrivals(c, t) - inp.demand[c][t], f"bal_{c}_{t}"
        prob += extra[c] == stock[(c, len(months) - 1)] - inp.safety[c], f"closing_{c}"
    for t in range(len(months)):
        prob += pulp.lpSum((inp.opening[c] if t == 0 else stock[(c, t - 1)]) + arrivals(c, t)
                           for c in cfg["commodities"]) <= inp.silo_t, f"silo_{t}"
        prob += pulp.lpSum(x[i] for i, o in enumerate(options) if o.arrival == months[t]) <= inp.max_cargoes, f"port_{t}"

    prob += (pulp.lpSum(S * x[i] * o.total for i, o in enumerate(options))
             + pulp.lpSum(stock[k] * carry[k[0]] for k in stock)
             - pulp.lpSum(extra[c] * _replacement(options, c, months[-1]) for c in cfg["commodities"]))

    prob.solve(pulp.PULP_CBC_CMD(msg=False, timeLimit=time_limit))
    status = pulp.LpStatus[prob.status]
    if status != "Optimal":
        return PlanResult(status, pd.DataFrame(), pd.DataFrame(), {}, options)
    cargoes = {i: int(round(v.value())) for i, v in x.items() if v.value() and v.value() > 0.5}
    stock_df, cost = _evaluate(cargoes, options, inp, cfg, carry)
    return PlanResult(status, _purchase_frame(cargoes, options, inp, fx), stock_df, cost, options)


def baseline(curves: dict[str, dict[YM, float]], cfg: dict, inp: PlanInputs, fx: float,
             origin: str | None = None, cheapest: bool = False,
             offers: list | None = None, offers_only: bool = False) -> PlanResult:
    """Just-in-time benchmark: each month buy just enough cargoes.
    cheapest=False -> always from the usual origin (cheapest open one if out of season).
    cheapest=True  -> from the cheapest open origin that month (a sharp buyer, no optimizer)."""
    origin = None if cheapest else (origin or cfg["operations"]["baseline_origin"])
    months = inp.month_list()
    options = option_matrix(curves, cfg, months, offers, offers_only)
    carry = _carry_rates(options, cfg)
    cargoes: dict[int, int] = {}
    covered = True
    for c in cfg["commodities"]:
        s = inp.opening[c]
        for t, m in enumerate(months):
            need = inp.safety[c] + inp.demand[c][t] - s
            n = max(0, math.ceil(need / inp.cargo_t - 1e-9))
            cands = sorted((i for i, o in enumerate(options) if o.commodity == c and o.arrival == m),
                           key=lambda i: (options[i].origin != origin, options[i].total))
            bought = 0
            for i in cands:                      # usual origin first, then cheapest; respect offer caps
                if bought >= n:
                    break
                cap = options[i].max_cargoes
                take = n - bought if cap is None else min(n - bought, cap - cargoes.get(i, 0))
                if take > 0:
                    cargoes[i] = cargoes.get(i, 0) + take
                    bought += take
            covered &= bought >= n
            s += bought * inp.cargo_t - inp.demand[c][t]
    stock_df, cost = _evaluate(cargoes, options, inp, cfg, carry)
    silo_ok = (stock_df.groupby("t")["peak_t"].sum() <= inp.silo_t + 1e-6).all()
    cost["fits_silo"] = bool(silo_ok) and covered
    return PlanResult("Baseline", _purchase_frame(cargoes, options, inp, fx), stock_df, cost, options)


def explain(plan: PlanResult, base: PlanResult, cfg: dict) -> list[str]:
    """Plain-language reasons for each purchase in the optimal plan."""
    lines = []
    if plan.purchases.empty:
        return lines
    opts = plan.options
    for r in plan.purchases.itertuples():
        same_month = [o for o in opts if o.commodity == r.commodity and o.arrival == r.arrival_ym]
        alt = sorted((o for o in same_month if o.origin != r.origin), key=lambda o: o.total)
        bl = [o for o in same_month if o.origin == cfg["operations"]["baseline_origin"]]
        noun = "cargo" if r.cargoes == 1 else "cargoes"
        why = f"{r.arrival}: {r.cargoes} {noun} of {r.commodity} from {r.origin} at ${r.landed_usd_t:,.1f}/t"
        if bl and bl[0].origin != r.origin:
            why += f", ${bl[0].total - r.landed_usd_t:,.1f}/t below {bl[0].origin}"
        elif alt:
            why += f"; next best is {alt[0].origin} at ${alt[0].total - r.landed_usd_t:,.1f}/t more"
        else:
            why += "; the only origin in season"
        lines.append(why + ".")
    return lines


def carry_decisions(curves: dict[str, dict[YM, float]], cfg: dict, months: list[YM],
                    offers: list | None = None, offers_only: bool = False) -> pd.DataFrame:
    """Simple cash-and-carry view per commodity & month (cheapest open origin each way):
    buy for the first month and store, or lock the later month now?"""
    opts = option_matrix(curves, cfg, months, offers, offers_only)
    rows = []
    for c in cfg["commodities"]:
        first = [o for o in opts if o.commodity == c and o.arrival == months[0]]
        if not first:
            continue
        now = min(first, key=lambda o: o.total)
        for k, m in enumerate(months[1:], start=1):
            later = [o for o in opts if o.commodity == c and o.arrival == m]
            if not later:
                continue
            lock = min(later, key=lambda o: o.total)
            carry = carry_per_ton_month(now.total, cfg) * k
            store_cost = now.total + carry
            rows.append({
                "commodity": c, "need_month": m.label(), "months_stored": k,
                "buy_now_origin": now.origin, "buy_now_landed": now.total, "carry_cost": carry,
                "buy_now_and_store": store_cost, "lock_origin": lock.origin, "lock_later": lock.total,
                "spread": lock.total - now.total,
                "decision": "Buy now & store" if store_cost < lock.total else "Lock later month now",
                "saving_usd_t": abs(store_cost - lock.total),
            })
    return pd.DataFrame(rows)
