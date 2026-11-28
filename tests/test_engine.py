import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from coverplanner import backtest, load_config
from coverplanner.landed import carry_per_ton_month, is_available, landed_cost
from coverplanner.optimizer import PlanInputs, baseline, carry_decisions, optimise
from coverplanner.units import YM, cents_bu_to_usd_t, contract_ticker, covering_contract, front_contract

CORN_MONTHS = [3, 5, 7, 9, 12]


@pytest.fixture
def cfg():
    return load_config()


def flat_curve(corn=180.0, soy=460.0, slope=0.0, start=YM(2027, 1), n=14):
    """Synthetic curve: every contract month priced flat (+ slope $/t per month)."""
    out = {"corn": {}, "soybeans": {}}
    for i in range(n):
        m = start.add(i)
        out["corn"][m] = corn + slope * i
        out["soybeans"][m] = soy + slope * i
    return out


# ---------------------------------------------------------------- units
def test_bushel_conversion():
    assert cents_bu_to_usd_t(100, "corn") == pytest.approx(39.368, abs=1e-3)
    assert cents_bu_to_usd_t(100, "soybeans") == pytest.approx(36.744, abs=1e-3)


def test_contract_mapping():
    assert contract_ticker("ZC", YM(2027, 3)) == "ZCH27.CBT"
    assert covering_contract(YM(2027, 1), CORN_MONTHS) == YM(2027, 3)
    assert covering_contract(YM(2027, 3), CORN_MONTHS) == YM(2027, 3)
    assert covering_contract(YM(2027, 10), CORN_MONTHS) == YM(2027, 12)
    assert front_contract(date(2027, 3, 10), CORN_MONTHS) == YM(2027, 3)
    assert front_contract(date(2027, 3, 20), CORN_MONTHS) == YM(2027, 5)


# ---------------------------------------------------------------- landed cost
def test_landed_cost_formula(cfg):
    lc = landed_cost("corn", "US Gulf", 200.0, cfg, YM(2027, 3), YM(2027, 3))
    c = cfg["costs"]
    cfr = 200 + 35 + 45
    cif = cfr * (1 + c["insurance_pct_of_cfr"] / 100)
    expected = cif + c["port_and_discharge_usd_t"] + cif * (c["import_duty_pct"] + c["bank_lc_fee_pct"]) / 100
    assert lc.total == pytest.approx(expected)


def test_seasonality(cfg):
    assert is_available("corn", "Brazil", 8, cfg)
    assert not is_available("corn", "Brazil", 4, cfg)
    assert not is_available("soybeans", "Black Sea", 1, cfg)


def test_carry_cost(cfg):
    c = cfg["costs"]
    assert carry_per_ton_month(240, cfg) == pytest.approx(
        c["storage_usd_t_month"] + 240 * c["financing_rate_pct_year"] / 1200 + 240 * c["shrink_pct_month"] / 100)


# ---------------------------------------------------------------- optimizer
def test_plan_meets_demand_and_capacity(cfg):
    inp = PlanInputs.from_config(cfg, YM(2027, 1))
    plan = optimise(flat_curve(slope=1.0), cfg, inp, fx=50)
    assert plan.status == "Optimal"
    st = plan.stock
    for c, safety in inp.safety.items():
        assert (st[st.commodity == c].closing_t >= safety - 1e-6).all()
    assert (st.groupby("t").peak_t.sum() <= inp.silo_t + 1e-6).all()
    assert (plan.purchases.groupby("arrival").cargoes.sum() <= inp.max_cargoes).all()


def test_plan_never_worse_than_benchmarks(cfg):
    inp = PlanInputs.from_config(cfg, YM(2027, 1))
    for slope in (-2.0, 0.0, 1.0, 8.0):
        cur = flat_curve(slope=slope)
        plan = optimise(cur, cfg, inp, fx=50)
        for b in (baseline(cur, cfg, inp, 50), baseline(cur, cfg, inp, 50, cheapest=True)):
            if b.cost["fits_silo"]:
                assert plan.cost["net_cost_usd"] <= b.cost["net_cost_usd"] + 1e-3


def test_deterministic(cfg):
    inp = PlanInputs.from_config(cfg, YM(2027, 1))
    a = optimise(flat_curve(slope=1.0), cfg, inp, fx=50)
    b = optimise(flat_curve(slope=1.0), cfg, inp, fx=50)
    assert a.cost["net_cost_usd"] == pytest.approx(b.cost["net_cost_usd"])


def test_infeasible_settings_reported(cfg):
    inp = PlanInputs.from_config(cfg, YM(2027, 1), {"silo_capacity_t": 100_000})
    assert optimise(flat_curve(), cfg, inp, fx=50).status != "Optimal"


def test_steep_contango_favours_storing(cfg):
    """If later months cost far more than holding grain, buy early and store."""
    months = [YM(2027, 1).add(i) for i in range(4)]
    cd = carry_decisions(flat_curve(slope=30.0), cfg, months)
    # soybeans have a contract every 1-2 months, so each later month is priced higher
    assert (cd[cd.commodity == "soybeans"].decision == "Buy now & store").all()
    # Jan-Mar corn all price off the March contract (no gap to earn), April prices off May
    corn = cd[cd.commodity == "corn"].set_index("need_month").decision
    assert corn["Mar 2027"] == "Lock later month now" and corn["Apr 2027"] == "Buy now & store"
    cd = carry_decisions(flat_curve(slope=0.0), cfg, months)
    assert (cd[cd.commodity == "corn"].decision == "Lock later month now").all()


# ---------------------------------------------------------------- backtest
def test_backtest_uses_same_day_prices_only(cfg):
    days = pd.date_range("2027-01-01", "2027-02-26", freq="D")
    rows = []
    for d in days:
        rows += [{"date": d, "ticker": "ZCH27.CBT", "close": 450.0},
                 {"date": d, "ticker": "ZCK27.CBT", "close": 500.0},   # +$19.7/t: more than 2 months carry
                 {"date": d, "ticker": "EGP=X", "close": 50.0}]
    # a crash in the future must not change any decision made before it
    rows += [{"date": pd.Timestamp("2027-03-05"), "ticker": "ZCK27.CBT", "close": 300.0}]
    bt = backtest.run(pd.DataFrame(rows), cfg)
    early = bt[bt.date < "2027-03-01"]
    assert not early.empty
    assert (early.choice == "Buy now & store").all()
    assert (early.saving_vs_lock_usd_t > 0).all()
