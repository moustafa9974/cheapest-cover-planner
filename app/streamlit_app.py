"""Cheapest Cover Planner dashboard.

    .venv\\Scripts\\streamlit run app\\streamlit_app.py
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from coverplanner import backtest, load_config  # noqa: E402
from coverplanner.data import build_live_curve, curve_dict, load_history, load_live, refresh_history  # noqa: E402
from coverplanner.landed import option_matrix, options_frame  # noqa: E402
from coverplanner.optimizer import PlanInputs, baseline, carry_decisions, explain, optimise  # noqa: E402
from coverplanner.units import YM  # noqa: E402

st.set_page_config(page_title="Cheapest Cover Planner", page_icon="🌽", layout="wide")

# Categorical order (fixed, never cycled): entity -> color
COMMODITY_COLOR = {"corn": "#2a78d6", "soybeans": "#eb6834"}
ORIGIN_COLOR = {"US Gulf": "#2a78d6", "Brazil": "#eb6834", "Argentina": "#1baf7a", "Black Sea": "#eda100"}
MUTED = "#8a8984"


def fmt_usd(v: float) -> str:
    a = abs(v)
    if a >= 1e6:
        return f"${v / 1e6:,.2f}M"
    if a >= 1e3:
        return f"${v / 1e3:,.0f}k"
    return f"${v:,.2f}"


def fmt_egp(v: float) -> str:
    return f"{v / 1e6:,.1f}M EGP" if abs(v) >= 1e6 else f"{v:,.0f} EGP"


def style(fig: go.Figure, height: int = 340, ytitle: str = "") -> go.Figure:
    fig.update_layout(height=height, margin=dict(l=8, r=8, t=30, b=8), hovermode="x unified",
                      legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
                      yaxis_title=ytitle, bargap=0.35)
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(gridcolor="rgba(128,128,128,0.15)", zeroline=False)
    return fig


# ------------------------------------------------------------------ data
@st.cache_data(show_spinner=False)
def _live():
    return load_live()


@st.cache_data(show_spinner=False)
def _history():
    return load_history()


if "cfg" not in st.session_state:
    st.session_state.cfg = load_config()
cfg = st.session_state.cfg

try:
    curve, fx_live, fx_asof = _live()
except FileNotFoundError:
    st.error("No market data yet. Run `scripts/refresh_data.py` or press **Refresh market data** in the sidebar.")
    curve, fx_live, fx_asof = None, 0.0, ""

# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.header("Plan settings")
    op = cfg["operations"]
    months_n = st.slider("Months to plan", 3, 12, int(op["planning_months"]))
    st.caption("Monthly consumption (tons)")
    d_corn = st.number_input("Corn demand / month", 0, 1_000_000, int(op["monthly_demand_t"]["corn"]), 5_000)
    d_soy = st.number_input("Soybean demand / month", 0, 1_000_000, int(op["monthly_demand_t"]["soybeans"]), 5_000)
    with st.expander("Stock, silo and port"):
        o_corn = st.number_input("Corn opening stock", 0, 1_000_000, int(op["opening_stock_t"]["corn"]), 5_000)
        o_soy = st.number_input("Soybean opening stock", 0, 1_000_000, int(op["opening_stock_t"]["soybeans"]), 5_000)
        s_corn = st.number_input("Corn safety stock", 0, 1_000_000, int(op["min_closing_stock_t"]["corn"]), 5_000)
        s_soy = st.number_input("Soybean safety stock", 0, 1_000_000, int(op["min_closing_stock_t"]["soybeans"]), 5_000)
        cargo = st.number_input("Cargo size (t)", 10_000, 80_000, int(op["cargo_size_t"]), 5_000)
        silo = st.number_input("Silo capacity (t)", 50_000, 2_000_000, int(op["silo_capacity_t"]), 10_000)
        port = st.number_input("Max cargoes / month", 1, 20, int(op["max_cargoes_per_month"]))
    with st.expander("Money"):
        fin = st.number_input("Financing rate % / year", 0.0, 60.0, float(cfg["costs"]["financing_rate_pct_year"]), 0.5)
        stor = st.number_input("Storage $/t/month", 0.0, 20.0, float(cfg["costs"]["storage_usd_t_month"]), 0.25)
        fx = st.number_input("USD/EGP", 1.0, 500.0, round(fx_live, 2) or 50.0, 0.1,
                             help=f"Live rate {fx_live:.2f} as of {fx_asof}")
    cfg["costs"]["financing_rate_pct_year"] = fin
    cfg["costs"]["storage_usd_t_month"] = stor
    st.divider()
    if st.button("Refresh market data", use_container_width=True):
        with st.spinner("Downloading CBOT curve and USD/EGP..."):
            h = refresh_history()
            build_live_curve(history=h)
        st.cache_data.clear()
        st.rerun()
    if curve is not None:
        st.caption(f"Prices as of **{curve.as_of.max()}** · Yahoo Finance (CBOT, delayed)")

if curve is None:
    st.stop()

curves = curve_dict(curve)
start = YM.of(pd.Timestamp(curve.as_of.max()).date()).add(1)
inp = PlanInputs.from_config(cfg, start, {
    "planning_months": months_n, "cargo_size_t": cargo, "silo_capacity_t": silo,
    "max_cargoes_per_month": port,
    "monthly_demand_t": {"corn": d_corn, "soybeans": d_soy},
    "opening_stock_t": {"corn": o_corn, "soybeans": o_soy},
    "min_closing_stock_t": {"corn": s_corn, "soybeans": s_soy},
})
months = inp.month_list()

st.title("Cheapest Cover Planner")
st.caption("Finds the cheapest way to cover Cairo 3A-style corn & soybean needs using only prices that can be "
           "locked today. No forecasts. Same inputs → same answer.")
st.warning("Origin premiums, freight and fees are **illustrative placeholders** (see *Assumptions*). "
           "CBOT futures and USD/EGP are live market data. Replace placeholders with real supplier quotes.",
           icon="⚠️")

tab_plan, tab_landed, tab_carry, tab_bt, tab_assume = st.tabs(
    ["📋 Plan", "🚢 Landed cost", "⚖️ Buy now or lock?", "🔁 Backtest", "⚙️ Assumptions"])

# ------------------------------------------------------------------ plan
with tab_plan:
    plan = optimise(curves, cfg, inp, fx)
    if plan.status != "Optimal":
        st.error(f"No plan fits these settings (solver status: **{plan.status}**). Usually the silo is too small "
                 "for whole cargoes plus safety stock, or the port limit is too low for the demand. "
                 "Try a bigger silo, smaller cargoes or a higher cargo limit.")
        st.stop()
    usual = baseline(curves, cfg, inp, fx)
    sharp = baseline(curves, cfg, inp, fx, cheapest=True)
    s_usual = usual.cost["net_cost_usd"] - plan.cost["net_cost_usd"]
    s_sharp = sharp.cost["net_cost_usd"] - plan.cost["net_cost_usd"]
    tons = plan.cost["tons_consumed"]

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Plan cost", fmt_usd(plan.cost["net_cost_usd"]), help="Purchases + storage/interest/shrink − value of extra closing stock")
    k2.metric(f"Saving vs always {cfg['operations']['baseline_origin']}", fmt_usd(s_usual),
              f"{s_usual / tons:,.2f} $/t · {fmt_egp(s_usual * fx)}", delta_color="normal")
    k3.metric("Saving vs sharp buyer", fmt_usd(s_sharp), f"{s_sharp / tons:,.2f} $/t · {fmt_egp(s_sharp * fx)}",
              help="Benchmark buys just-in-time from the cheapest open origin each month. This gap is what the "
                   "optimizer's timing/stock planning adds on top of picking the cheapest origin.")
    k4.metric("Tons covered", f"{tons:,.0f}", f"{len(plan.purchases)} purchase lines · {int(plan.purchases.cargoes.sum())} cargoes",
              delta_color="off")
    if not usual.cost.get("fits_silo", True):
        st.caption("Note: the usual-origin benchmark would overflow the silo in some month.")

    st.subheader("What to lock today")
    show = plan.purchases.drop(columns=["arrival_ym"]).rename(columns={
        "arrival": "Arrives", "commodity": "Commodity", "origin": "Origin", "cargoes": "Cargoes", "tons": "Tons",
        "priced_off": "CBOT contract", "futures_usd_t": "Futures $/t", "premium_usd_t": "Premium $/t",
        "freight_usd_t": "Freight $/t", "landed_usd_t": "Landed $/t", "landed_egp_t": "Landed EGP/t",
        "value_usd": "Value $"})
    st.dataframe(show, hide_index=True, use_container_width=True, column_config={
        "Tons": st.column_config.NumberColumn(format="%,d"),
        **{c: st.column_config.NumberColumn(format="%.1f") for c in ["Futures $/t", "Premium $/t", "Freight $/t", "Landed $/t"]},
        "Landed EGP/t": st.column_config.NumberColumn(format="%,.0f"),
        "Value $": st.column_config.NumberColumn(format="$%,.0f")})
    with st.expander("Why these choices", expanded=True):
        for line in explain(plan, usual, cfg):
            st.markdown(f"- {line}")

    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Stock in silos (peak after unloading)")
        sp = plan.stock.pivot(index="t", columns="commodity", values="peak_t")
        fig = go.Figure()
        for c in sp.columns:
            fig.add_bar(x=[m.label() for m in months], y=sp[c], name=c.title(),
                        marker_color=COMMODITY_COLOR[c], marker_line_width=0,
                        hovertemplate="%{y:,.0f} t")
        fig.add_hline(y=inp.silo_t, line_dash="dot", line_color=MUTED,
                      annotation_text=f"Silo capacity {inp.silo_t:,.0f} t", annotation_position="top left")
        fig.update_layout(barmode="stack")
        st.plotly_chart(style(fig, ytitle="tons"), use_container_width=True)
    with c2:
        st.subheader("Exchange-rate scenarios")
        st.caption("Dollar prices are locked; USD/EGP is the one open leg, so it is shown as what-ifs, not a forecast.")
        rows = []
        for sh in cfg["fx"]["scenario_shifts_pct"]:
            r = fx * (1 + sh / 100)
            rows.append({"USD/EGP": f"{r:,.2f}", "Shift": f"{sh:+d}%",
                         "Plan cost (EGP)": plan.cost["net_cost_usd"] * r,
                         "Per ton (EGP)": plan.cost["net_usd_per_ton"] * r})
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True, column_config={
            "Plan cost (EGP)": st.column_config.NumberColumn(format="%,.0f"),
            "Per ton (EGP)": st.column_config.NumberColumn(format="%,.0f")})
        cb = plan.cost
        st.markdown(f"**Cost build-up:** purchases {fmt_usd(cb['purchases_usd'])} + storage/interest/shrink "
                    f"{fmt_usd(cb['carry_usd'])} − extra closing stock {fmt_usd(cb['closing_stock_credit_usd'])} "
                    f"= **{fmt_usd(cb['net_cost_usd'])}**")

# ------------------------------------------------------------------ landed
with tab_landed:
    opts = options_frame(option_matrix(curves, cfg, months), fx)
    com = st.radio("Commodity", list(cfg["commodities"]), horizontal=True,
                   format_func=lambda c: cfg["commodities"][c]["label"], key="landed_com")
    sub = opts[opts.commodity == com]
    st.subheader("Landed cost by origin and arrival month ($/t)")
    st.caption("Blank = origin out of season that month.")
    fig = go.Figure()
    for o in cfg["origins"]:
        s = sub[sub.origin == o].set_index("arrival").reindex([m.label() for m in months])
        if s["landed_usd_t"].notna().any():
            fig.add_scatter(x=s.index, y=s["landed_usd_t"], name=o, mode="lines+markers",
                            line=dict(color=ORIGIN_COLOR[o], width=2), marker=dict(size=9),
                            hovertemplate=f"{o}: $%{{y:,.1f}}/t<extra></extra>")
    st.plotly_chart(style(fig, ytitle="$ per ton landed"), use_container_width=True)

    st.subheader("Where the money goes, one ton")
    pick_m = st.selectbox("Arrival month", [m.label() for m in months], key="landed_m")
    one = sub[sub.arrival == pick_m]
    parts = ["futures", "premium", "freight", "insurance", "port", "duty", "bank"]
    names = ["CBOT futures", "Origin premium", "Ocean freight", "Insurance", "Port & discharge", "Import duty", "Bank / LC"]
    fig = go.Figure()
    for p, n, col in zip(parts, names, ["#2a78d6", "#6da7ec", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#6250d6"]):
        fig.add_bar(y=one.origin, x=one[p], name=n, orientation="h", marker_color=col,
                    marker_line_color="rgba(255,255,255,0.9)", marker_line_width=2,
                    hovertemplate=f"{n}: $%{{x:,.1f}}/t<extra></extra>")
    fig.update_layout(barmode="stack", hovermode="y unified")
    st.plotly_chart(style(fig, height=80 + 60 * max(len(one), 1), ytitle=""), use_container_width=True)
    tbl = one[["origin", "contract", "futures", "premium", "freight", "insurance", "port", "duty", "bank",
               "landed_usd_t", "landed_egp_t"]].sort_values("landed_usd_t")
    st.dataframe(tbl.round(2), hide_index=True, use_container_width=True)

# ------------------------------------------------------------------ carry
with tab_carry:
    st.subheader("Buy for the first month and store, or lock the later month now?")
    st.markdown("**Rule:** if *(later price − today's price)* is bigger than *(storage + interest + shrink)*, buying now "
                "and storing is cheaper. Otherwise lock the later month now. Both prices are tradable today.")
    cd = carry_decisions(curves, cfg, months)
    com2 = st.radio("Commodity", list(cfg["commodities"]), horizontal=True,
                    format_func=lambda c: cfg["commodities"][c]["label"], key="carry_com")
    cs = cd[cd.commodity == com2]
    fig = go.Figure()
    fig.add_scatter(x=cs.need_month, y=cs.buy_now_and_store, name="Buy now + store",
                    line=dict(color="#eb6834", width=2), marker=dict(size=9), mode="lines+markers",
                    hovertemplate="Buy now + store: $%{y:,.1f}/t<extra></extra>")
    fig.add_scatter(x=cs.need_month, y=cs.lock_later, name="Lock that month now",
                    line=dict(color="#2a78d6", width=2), marker=dict(size=9), mode="lines+markers",
                    hovertemplate="Lock later: $%{y:,.1f}/t<extra></extra>")
    st.plotly_chart(style(fig, ytitle="$ per ton landed"), use_container_width=True)
    st.dataframe(cs.drop(columns=["commodity"]).round(2), hide_index=True, use_container_width=True)

# ------------------------------------------------------------------ backtest
with tab_bt:
    st.subheader("Would the rule have saved money? (Oct 2024 → today)")
    st.markdown(
        "Every Friday, for every later contract month quoted that day, compare **buy the nearby contract and store** "
        "against **lock the later contract**, using only that day's prices. Because both are locked on the day, "
        "there is no hindsight. The rule can never lose to a fixed habit; the question is **how much each habit "
        "left on the table**.")
    hist = _history()
    bt = backtest.run(hist, cfg, cargo_t=cargo)
    if bt.empty:
        st.info("Not enough historical contract data.")
    else:
        sm = backtest.summary(bt)
        cols = st.columns(len(sm))
        for col, (c, r) in zip(cols, sm.iterrows()):
            col.metric(f"{c.title()}: cost of 'always buy now & store'",
                       f"{r.avg_saving_vs_always_store_usd_t:,.1f} $/t",
                       f"{fmt_usd(r.avg_saving_vs_store_per_cargo_usd)} per cargo · {int(r.decisions)} decisions",
                       delta_color="off")
        for c, r in sm.iterrows():
            st.markdown(f"- **{c.title()}**: storing won **{r.pct_store_wins:.0f}%** of the time. On average the "
                        f"market paid **{r.avg_pct_of_full_carry:.0f}%** of the full cost of storing "
                        f"(best case {r.max_pct_of_full_carry:.0f}%). It has to pay over 100% before storing wins.")
        st.subheader("How much of the storage cost did the market pay?")
        fig = go.Figure()
        for c in cfg["commodities"]:
            s = bt[bt.commodity == c].groupby("date")["pct_of_full_carry"].mean()
            fig.add_scatter(x=s.index, y=s.values, name=c.title(), mode="markers",
                            marker=dict(size=8, color=COMMODITY_COLOR[c], line=dict(width=2, color="white")),
                            hovertemplate=f"{c}: %{{y:.0f}}% of full carry<extra></extra>")
        fig.add_hline(y=100, line_dash="dot", line_color=MUTED,
                      annotation_text="100% = storing breaks even", annotation_position="top left")
        st.plotly_chart(style(fig, ytitle="% of full carry"), use_container_width=True)
        hist_cov = bt.groupby(["commodity", "target"]).size().rename("decisions").reset_index()
        with st.expander("Decision log and data coverage"):
            st.caption("Yahoo Finance removed most expired contracts, so only these target months have history. "
                       "With the company's own purchase records this becomes an exact backtest.")
            st.dataframe(hist_cov, hide_index=True)
            st.dataframe(bt.round(2), hide_index=True, use_container_width=True)

# ------------------------------------------------------------------ assumptions
with tab_assume:
    st.subheader("Assumptions (edit to match real quotes)")
    st.caption("Changes apply to this browser session. To make them permanent, edit config/assumptions.json.")
    rows = []
    for o, v in cfg["origins"].items():
        rows.append({"origin": o, "freight_usd_t": v["freight_usd_t"],
                     "corn_premium": v["premium_usd_t"].get("corn"),
                     "soy_premium": v["premium_usd_t"].get("soybeans"),
                     "corn_months": ",".join(map(str, v["available_months"].get("corn", []))),
                     "soy_months": ",".join(map(str, v["available_months"].get("soybeans", [])))})
    ed = st.data_editor(pd.DataFrame(rows), hide_index=True, use_container_width=True, disabled=["origin"],
                        column_config={"corn_months": st.column_config.TextColumn(help="Shipping months, e.g. 7,8,9"),
                                       "soy_months": st.column_config.TextColumn(help="Empty = not offered")})
    costs = st.data_editor(pd.DataFrame([cfg["costs"]]), hide_index=True, use_container_width=True)
    if st.button("Apply assumptions"):
        new = copy.deepcopy(cfg)
        for r in ed.itertuples():
            o = new["origins"][r.origin]
            o["freight_usd_t"] = float(r.freight_usd_t)
            for key, col, mcol in [("corn", r.corn_premium, r.corn_months), ("soybeans", r.soy_premium, r.soy_months)]:
                months_txt = str(mcol or "").strip()
                if pd.notna(col) and months_txt:
                    o["premium_usd_t"][key] = float(col)
                    o["available_months"][key] = [int(x) for x in months_txt.split(",") if x.strip()]
                else:
                    o["premium_usd_t"].pop(key, None)
                    o["available_months"].pop(key, None)
        new["costs"] = {k: float(v) for k, v in costs.iloc[0].to_dict().items()}
        st.session_state.cfg = new
        st.rerun()
