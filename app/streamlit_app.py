"""Cheapest Cover Planner dashboard.

    .venv\\Scripts\\streamlit run app\\streamlit_app.py
"""
from __future__ import annotations

import copy
import html
import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from coverplanner import backtest, load_config  # noqa: E402
from coverplanner.data import build_live_curve, curve_dict, load_history, load_live, refresh_history  # noqa: E402
from coverplanner.landed import option_matrix, options_frame  # noqa: E402
from coverplanner.optimizer import PlanInputs, baseline, carry_decisions, explain, optimise  # noqa: E402
from coverplanner.units import YM  # noqa: E402

st.set_page_config(page_title="Cheapest Cover Planner", page_icon=str(ROOT / "assets" / "favicon.png"),
                   layout="wide", initial_sidebar_state="expanded")

# ------------------------------------------------------------------ design tokens
INK, INK_2, INK_3 = "#1b1b19", "#52514e", "#8a8984"
LINE, SURFACE, CANVAS = "#e4e3de", "#ffffff", "#f6f6f3"
NAVY, BLUE, GOOD = "#102848", "#1c5cab", "#0f7a3d"
FONT = "IBM Plex Sans, -apple-system, Segoe UI, sans-serif"

# Categorical order (fixed, never cycled): entity -> color
COMMODITY_COLOR = {"corn": "#2a78d6", "soybeans": "#eb6834"}
ORIGIN_COLOR = {"US Gulf": "#2a78d6", "Brazil": "#eb6834", "Argentina": "#1baf7a", "Black Sea": "#eda100"}
COST_PARTS = [("futures", "CBOT futures", "#184f95"), ("premium", "Origin premium", "#6da7ec"),
              ("freight", "Ocean freight", "#eb6834"), ("insurance", "Insurance", "#1baf7a"),
              ("port", "Port & discharge", "#eda100"), ("duty", "Import duty", "#e87ba4"),
              ("bank", "Bank / LC fees", "#6250d6")]

st.markdown(f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&display=swap');
html, body, [class*="css"], .stMarkdown, .stDataFrame, button, input, label, textarea {{ font-family: {FONT}; }}
[data-testid="stHeader"] {{ background: transparent; }}
[data-testid="stToolbar"], [data-testid="stDecoration"], footer {{ display: none !important; }}
.block-container {{ padding-top: 1.6rem; padding-bottom: 3rem; max-width: 1320px; }}

/* sidebar */
[data-testid="stSidebar"] {{ background: {SURFACE}; border-right: 1px solid {LINE}; }}
[data-testid="stSidebar"] .block-container {{ padding-top: 1.2rem; }}
.side-brand {{ display:flex; align-items:center; gap:10px; margin: 0 0 18px 0; }}
.side-brand .mark {{ width:30px; height:30px; border-radius:7px; background:{NAVY};
  display:flex; align-items:flex-end; justify-content:center; gap:3px; padding:6px 6px; box-sizing:border-box; }}
.side-brand .mark i {{ display:block; width:4px; border-radius:1px; background:#94b8e6; }}
.side-brand .mark i:last-child {{ background:#fff; }}
.side-brand b {{ font-size:14px; color:{INK}; font-weight:600; letter-spacing:.1px; }}
.side-brand span {{ display:block; font-size:11px; color:{INK_3}; }}
.side-h {{ font-size:11px; font-weight:600; letter-spacing:.08em; text-transform:uppercase;
  color:{INK_3}; margin: 18px 0 6px 0; padding-top: 14px; border-top: 1px solid {LINE}; }}
.side-h.first {{ border-top:none; padding-top:0; margin-top:4px; }}
.side-foot {{ font-size:11.5px; color:{INK_3}; line-height:1.5; margin-top:10px; }}

/* page header */
.hdr {{ display:flex; justify-content:space-between; align-items:flex-end; gap:24px; flex-wrap:wrap;
  padding-bottom:18px; border-bottom:1px solid {LINE}; margin-bottom:18px; }}
.hdr .eyebrow {{ font-size:11.5px; font-weight:600; letter-spacing:.12em; text-transform:uppercase; color:{BLUE}; }}
.hdr h1 {{ font-size:30px; font-weight:600; color:{INK}; margin:4px 0 6px 0; padding:0; letter-spacing:-.3px; }}
.hdr p {{ font-size:14px; color:{INK_2}; margin:0; max-width:640px; }}
.chips {{ display:flex; gap:8px; flex-wrap:wrap; }}
.chip {{ background:{SURFACE}; border:1px solid {LINE}; border-radius:6px; padding:7px 12px; min-width:110px; }}
.chip small {{ display:block; font-size:10.5px; letter-spacing:.08em; text-transform:uppercase; color:{INK_3}; }}
.chip b {{ font-size:14px; font-weight:600; color:{INK}; font-variant-numeric: tabular-nums; }}

/* note */
.note {{ border:1px solid {LINE}; border-left:3px solid #c98500; background:{SURFACE}; border-radius:6px;
  padding:10px 14px; font-size:13px; color:{INK_2}; margin-bottom:6px; }}
.note b {{ color:{INK}; font-weight:600; }}

/* tabs */
.stTabs [data-baseweb="tab-list"] {{ gap: 28px; border-bottom:1px solid {LINE}; }}
.stTabs [data-baseweb="tab"] {{ height:44px; padding:0 2px; background:transparent; }}
.stTabs [data-baseweb="tab"] p {{ font-size:14px; font-weight:500; color:{INK_2}; }}
.stTabs [aria-selected="true"] p {{ color:{INK}; font-weight:600; }}
.stTabs [data-baseweb="tab-highlight"] {{ background:{BLUE}; height:2px; }}
.stTabs [data-baseweb="tab-border"] {{ display:none; }}

/* KPI cards */
.kpis {{ display:grid; grid-template-columns: repeat(4, minmax(0,1fr)); gap:12px; margin: 18px 0 8px 0; }}
.kpi {{ background:{SURFACE}; border:1px solid {LINE}; border-radius:8px; padding:14px 16px 13px; }}
.kpi small {{ display:block; font-size:11px; font-weight:600; letter-spacing:.08em; text-transform:uppercase; color:{INK_3}; }}
.kpi b {{ display:block; font-size:26px; font-weight:600; color:{INK}; margin:6px 0 2px; letter-spacing:-.4px;
  font-variant-numeric: tabular-nums; white-space:nowrap; }}
.kpi span {{ font-size:12.5px; color:{INK_2}; font-variant-numeric: tabular-nums; }}
.kpi span.good {{ color:{GOOD}; font-weight:500; }}
@media (max-width: 900px) {{ .kpis {{ grid-template-columns: repeat(2, minmax(0,1fr)); }} }}

/* section titles */
.sec {{ margin: 26px 0 10px 0; }}
.sec h3 {{ font-size:17px; font-weight:600; color:{INK}; margin:0; padding:0; }}
.sec p {{ font-size:13px; color:{INK_2}; margin:3px 0 0 0; }}

/* reasons list */
.reasons {{ background:{SURFACE}; border:1px solid {LINE}; border-radius:8px; padding:6px 16px; }}
.reasons div {{ display:flex; gap:14px; padding:9px 0; border-bottom:1px solid #efeee9; font-size:13.5px; color:{INK_2}; }}
.reasons div:last-child {{ border-bottom:none; }}
.reasons div b {{ min-width:76px; color:{INK}; font-weight:600; font-variant-numeric: tabular-nums; }}

/* callout for findings */
.finding {{ background:{SURFACE}; border:1px solid {LINE}; border-radius:8px; padding:14px 16px; font-size:13.5px;
  color:{INK_2}; line-height:1.55; }}
.finding b {{ color:{INK}; font-weight:600; }}

[data-testid="stDataFrame"] {{ border:1px solid {LINE}; border-radius:8px; overflow:hidden; }}
[data-testid="stExpander"] details {{ border:1px solid {LINE}; border-radius:8px; background:{SURFACE}; }}
.stButton button {{ border-radius:6px; font-weight:500; }}
.foot {{ margin-top:36px; padding-top:14px; border-top:1px solid {LINE}; font-size:12px; color:{INK_3}; }}
</style>
""", unsafe_allow_html=True)


# ------------------------------------------------------------------ helpers
def esc(s) -> str:
    return html.escape(str(s))


def fmt_usd(v: float) -> str:
    a = abs(v)
    if a >= 1e6:
        return f"${v / 1e6:,.2f}M"
    if a >= 1e3:
        return f"${v / 1e3:,.0f}k"
    return f"${v:,.2f}"


def fmt_egp(v: float) -> str:
    return f"EGP {v / 1e6:,.1f}M" if abs(v) >= 1e6 else f"EGP {v:,.0f}"


def section(title: str, sub: str = "") -> None:
    st.markdown(f'<div class="sec"><h3>{esc(title)}</h3>{f"<p>{esc(sub)}</p>" if sub else ""}</div>',
                unsafe_allow_html=True)


def kpi_row(items: list[tuple[str, str, str, bool]]) -> None:
    cards = "".join(f'<div class="kpi"><small>{esc(l)}</small><b>{esc(v)}</b>'
                    f'<span class="{"good" if g else ""}">{esc(s)}</span></div>' for l, v, s, g in items)
    st.markdown(f'<div class="kpis">{cards}</div>', unsafe_allow_html=True)


def side_h(text: str, first: bool = False) -> None:
    st.markdown(f'<div class="side-h{" first" if first else ""}">{esc(text)}</div>', unsafe_allow_html=True)


def style(fig: go.Figure, height: int = 340, ytitle: str = "", hover: str = "x unified") -> go.Figure:
    fig.update_layout(
        height=height, margin=dict(l=4, r=4, t=36, b=4), hovermode=hover,
        font=dict(family=FONT, size=12, color=INK_2),
        paper_bgcolor=SURFACE, plot_bgcolor=SURFACE,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, font=dict(size=12, color=INK_2),
                    bgcolor="rgba(0,0,0,0)", traceorder="normal"),
        hoverlabel=dict(bgcolor=SURFACE, bordercolor=LINE, font=dict(family=FONT, size=12, color=INK)),
        yaxis_title=dict(text=ytitle, font=dict(size=11, color=INK_3)), bargap=0.45,
    )
    fig.update_xaxes(showgrid=False, linecolor=LINE, ticks="", tickfont=dict(color=INK_3), automargin=True)
    fig.update_yaxes(gridcolor="#efeee9", zeroline=False, linecolor=LINE, tickfont=dict(color=INK_3),
                     separatethousands=True, automargin=True, showticklabels=True)
    return fig


def chart(fig: go.Figure) -> None:
    st.plotly_chart(fig, use_container_width=True, theme=None, config={"displayModeBar": False})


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
    curve, fx_live, fx_asof = None, 0.0, ""

# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.markdown('<div class="side-brand"><div class="mark"><i style="height:7px"></i><i style="height:12px">'
                '</i><i style="height:17px"></i></div><div><b>Cover Planner</b><span>Grain procurement</span>'
                '</div></div>', unsafe_allow_html=True)
    op = cfg["operations"]
    side_h("Planning horizon", first=True)
    months_n = st.slider("Months to plan", 3, 12, int(op["planning_months"]), label_visibility="collapsed")
    side_h("Monthly demand (t)")
    d_corn = st.number_input("Corn", 0, 1_000_000, int(op["monthly_demand_t"]["corn"]), 5_000)
    d_soy = st.number_input("Soybeans", 0, 1_000_000, int(op["monthly_demand_t"]["soybeans"]), 5_000)
    side_h("Stock and logistics")
    c1, c2 = st.columns(2)
    o_corn = c1.number_input("Corn stock", 0, 1_000_000, int(op["opening_stock_t"]["corn"]), 5_000)
    o_soy = c2.number_input("Soy stock", 0, 1_000_000, int(op["opening_stock_t"]["soybeans"]), 5_000)
    s_corn = c1.number_input("Corn safety", 0, 1_000_000, int(op["min_closing_stock_t"]["corn"]), 5_000)
    s_soy = c2.number_input("Soy safety", 0, 1_000_000, int(op["min_closing_stock_t"]["soybeans"]), 5_000)
    cargo = c1.number_input("Cargo size (t)", 10_000, 80_000, int(op["cargo_size_t"]), 5_000)
    port = c2.number_input("Cargoes / month", 1, 20, int(op["max_cargoes_per_month"]))
    silo = st.number_input("Silo capacity (t)", 50_000, 2_000_000, int(op["silo_capacity_t"]), 10_000)
    side_h("Finance")
    c1, c2 = st.columns(2)
    fin = c1.number_input("Interest % / yr", 0.0, 60.0, float(cfg["costs"]["financing_rate_pct_year"]), 0.5)
    stor = c2.number_input("Storage $/t/mo", 0.0, 20.0, float(cfg["costs"]["storage_usd_t_month"]), 0.25)
    fx = st.number_input("USD/EGP", 1.0, 500.0, round(fx_live, 2) or 50.0, 0.1,
                         help=f"Live rate {fx_live:.2f} as of {fx_asof}")
    cfg["costs"]["financing_rate_pct_year"] = fin
    cfg["costs"]["storage_usd_t_month"] = stor
    st.markdown('<div class="side-h">Market data</div>', unsafe_allow_html=True)
    if st.button("Refresh prices", use_container_width=True):
        with st.spinner("Downloading CBOT curve and USD/EGP"):
            h = refresh_history()
            build_live_curve(history=h)
        st.cache_data.clear()
        st.rerun()
    if curve is not None:
        st.markdown(f'<div class="side-foot">CBOT futures via Yahoo Finance, delayed.<br>'
                    f'Last close {esc(curve.as_of.max())}.</div>', unsafe_allow_html=True)

if curve is None:
    st.error("No market data found. Press Refresh prices in the sidebar, or run scripts/refresh_data.py.")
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
as_of = pd.Timestamp(curve.as_of.max()).strftime("%d %b %Y")

# ------------------------------------------------------------------ header
st.markdown(f"""
<div class="hdr">
  <div>
    <div class="eyebrow">Corn &amp; soybean procurement</div>
    <h1>Cheapest Cover Planner</h1>
    <p>The lowest-cost way to cover upcoming needs, built only from prices that can be locked today.
       No forecasts: the same inputs always give the same plan.</p>
  </div>
  <div class="chips">
    <div class="chip"><small>Market close</small><b>{as_of}</b></div>
    <div class="chip"><small>USD / EGP</small><b>{fx:,.2f}</b></div>
    <div class="chip"><small>Horizon</small><b>{months[0].label()} – {months[-1].label()}</b></div>
  </div>
</div>
<div class="note"><b>Data note.</b> CBOT futures and USD/EGP are live market data. Origin premiums, freight and port
fees are placeholder values; replace them with supplier quotes under Assumptions.</div>
""", unsafe_allow_html=True)

tab_plan, tab_landed, tab_carry, tab_bt, tab_assume = st.tabs(
    ["Procurement plan", "Landed cost", "Store or lock", "Backtest", "Assumptions"])

# ------------------------------------------------------------------ plan
with tab_plan:
    plan = optimise(curves, cfg, inp, fx)
    if plan.status != "Optimal":
        st.error(f"No plan satisfies these settings (solver status: {plan.status}). This usually means the silo "
                 "cannot hold whole cargoes plus safety stock, or the monthly cargo limit is below demand. "
                 "Increase silo capacity or the cargo limit, or reduce the cargo size.")
        st.stop()
    usual = baseline(curves, cfg, inp, fx)
    sharp = baseline(curves, cfg, inp, fx, cheapest=True)
    s_usual = usual.cost["net_cost_usd"] - plan.cost["net_cost_usd"]
    s_sharp = sharp.cost["net_cost_usd"] - plan.cost["net_cost_usd"]
    tons = plan.cost["tons_consumed"]
    kpi_row([
        ("Total plan cost", fmt_usd(plan.cost["net_cost_usd"]), f"{fmt_egp(plan.cost['net_cost_usd'] * fx)}", False),
        (f"Saving vs {cfg['operations']['baseline_origin']} only", fmt_usd(s_usual),
         f"{s_usual / tons:+,.2f} $/t  ·  {fmt_egp(s_usual * fx)}", s_usual > 0),
        ("Saving vs cheapest-origin buyer", fmt_usd(s_sharp),
         f"{s_sharp / tons:+,.2f} $/t  ·  {fmt_egp(s_sharp * fx)}", s_sharp > 0),
        ("Volume covered", f"{tons:,.0f} t",
         f"{int(plan.purchases.cargoes.sum())} cargoes over {months_n} months", False),
    ])
    if not usual.cost.get("fits_silo", True):
        st.caption(f"The {cfg['operations']['baseline_origin']}-only benchmark would exceed silo capacity in at least one month.")

    section("Purchases to lock today", "Each line is priced off today's CBOT contract for its arrival month.")
    show = plan.purchases.drop(columns=["arrival_ym"]).copy()
    show["commodity"] = show["commodity"].str.title()
    show = show.rename(columns={
        "arrival": "Arrival", "commodity": "Commodity", "origin": "Origin", "cargoes": "Cargoes", "tons": "Tons",
        "priced_off": "CBOT contract", "futures_usd_t": "Futures $/t", "premium_usd_t": "Premium $/t",
        "freight_usd_t": "Freight $/t", "landed_usd_t": "Landed $/t", "landed_egp_t": "Landed EGP/t",
        "value_usd": "Value $"})
    st.dataframe(show, hide_index=True, use_container_width=True, column_config={
        "Tons": st.column_config.NumberColumn(format="%,d"),
        **{c: st.column_config.NumberColumn(format="%.1f") for c in ["Futures $/t", "Premium $/t", "Freight $/t", "Landed $/t"]},
        "Landed EGP/t": st.column_config.NumberColumn(format="%,.0f"),
        "Value $": st.column_config.NumberColumn(format="$%,.0f")})

    section("Rationale")
    rows = []
    for line in explain(plan, usual, cfg):
        month, rest = line.split(": ", 1)
        rows.append(f"<div><b>{esc(month)}</b><span>{esc(rest[0].upper() + rest[1:])}</span></div>")
    st.markdown(f'<div class="reasons">{"".join(rows)}</div>', unsafe_allow_html=True)

    c1, c2 = st.columns([1.25, 1], gap="large")
    with c1:
        section("Silo utilisation", "Peak stock in the month, right after ships unload.")
        sp = plan.stock.pivot(index="t", columns="commodity", values="peak_t")
        fig = go.Figure()
        for c in sp.columns:
            fig.add_bar(x=[m.label() for m in months], y=sp[c], name=c.title(), marker_color=COMMODITY_COLOR[c],
                        marker_line_color=SURFACE, marker_line_width=2,
                        hovertemplate=f"{c.title()}: %{{y:,.0f}} t<extra></extra>")
        fig.add_hline(y=inp.silo_t, line_dash="dot", line_color=INK_3, line_width=1,
                      annotation_text=f"Capacity {inp.silo_t:,.0f} t", annotation_position="top left",
                      annotation_font=dict(size=11, color=INK_3))
        fig.update_layout(barmode="stack")
        chart(style(fig, ytitle="Tons"))
    with c2:
        section("Exchange-rate sensitivity", "Dollar prices are locked; USD/EGP is shown as scenarios.")
        rows = []
        for sh in cfg["fx"]["scenario_shifts_pct"]:
            r = fx * (1 + sh / 100)
            rows.append({"Scenario": "Current" if sh == 0 else f"{sh:+d}%", "USD/EGP": r,
                         "Plan cost (EGP)": plan.cost["net_cost_usd"] * r,
                         "Per ton (EGP)": plan.cost["net_usd_per_ton"] * r})
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True, column_config={
            "USD/EGP": st.column_config.NumberColumn(format="%.2f"),
            "Plan cost (EGP)": st.column_config.NumberColumn(format="%,.0f"),
            "Per ton (EGP)": st.column_config.NumberColumn(format="%,.0f")})
        cb = plan.cost
        st.markdown(f'<div class="finding"><b>Cost build-up</b><br>Purchases {fmt_usd(cb["purchases_usd"])}'
                    f' + storage, interest and shrink {fmt_usd(cb["carry_usd"])}'
                    f' − value of surplus closing stock {fmt_usd(cb["closing_stock_credit_usd"])}'
                    f' = <b>{fmt_usd(cb["net_cost_usd"])}</b></div>', unsafe_allow_html=True)

# ------------------------------------------------------------------ landed
with tab_landed:
    opts = options_frame(option_matrix(curves, cfg, months), fx)
    com = st.radio("Commodity", list(cfg["commodities"]), horizontal=True, label_visibility="collapsed",
                   format_func=lambda c: cfg["commodities"][c]["label"], key="landed_com")
    sub = opts[opts.commodity == com]
    section("Landed cost by origin", "USD per ton delivered to an Egyptian port. Gaps mean the origin is out of season.")
    fig = go.Figure()
    for o in cfg["origins"]:
        s = sub[sub.origin == o].set_index("arrival").reindex([m.label() for m in months])
        if s["landed_usd_t"].notna().any():
            fig.add_scatter(x=s.index, y=s["landed_usd_t"], name=o, mode="lines+markers",
                            line=dict(color=ORIGIN_COLOR[o], width=2),
                            marker=dict(size=8, line=dict(width=2, color=SURFACE)),
                            hovertemplate=f"{o}: $%{{y:,.1f}}/t<extra></extra>")
    chart(style(fig, ytitle="$ per ton"))

    section("Cost composition", "What makes up one ton for each origin in the selected month.")
    pick_m = st.selectbox("Arrival month", [m.label() for m in months], key="landed_m")
    one = sub[sub.arrival == pick_m].sort_values("landed_usd_t", ascending=False)
    fig = go.Figure()
    for p, n, col in COST_PARTS:
        fig.add_bar(y=one.origin, x=one[p], name=n, orientation="h", marker_color=col,
                    marker_line_color=SURFACE, marker_line_width=2,
                    hovertemplate=f"{n}: $%{{x:,.1f}}/t<extra></extra>")
    fig.update_layout(barmode="stack")
    chart(style(fig, height=110 + 56 * max(len(one), 1), hover="y unified"))
    tbl = one[["origin", "contract", "futures", "premium", "freight", "insurance", "port", "duty", "bank",
               "landed_usd_t", "landed_egp_t"]].sort_values("landed_usd_t")
    tbl.columns = ["Origin", "CBOT contract", "Futures", "Premium", "Freight", "Insurance", "Port", "Duty",
                   "Bank/LC", "Landed $/t", "Landed EGP/t"]
    st.dataframe(tbl, hide_index=True, use_container_width=True, column_config={
        **{c: st.column_config.NumberColumn(format="%.2f") for c in tbl.columns[2:-1]},
        "Landed EGP/t": st.column_config.NumberColumn(format="%,.0f")})

# ------------------------------------------------------------------ carry
with tab_carry:
    section("Buy now and store, or lock the later month?",
            "If the later month costs more than storage, interest and shrink combined, buying now is cheaper. "
            "Otherwise lock the later month today. Both prices are tradable now.")
    cd = carry_decisions(curves, cfg, months)
    com2 = st.radio("Commodity", list(cfg["commodities"]), horizontal=True, label_visibility="collapsed",
                    format_func=lambda c: cfg["commodities"][c]["label"], key="carry_com")
    cs = cd[cd.commodity == com2]
    fig = go.Figure()
    fig.add_scatter(x=cs.need_month, y=cs.buy_now_and_store, name="Buy now and store",
                    line=dict(color="#eb6834", width=2), marker=dict(size=8, line=dict(width=2, color=SURFACE)),
                    mode="lines+markers", hovertemplate="Buy now and store: $%{y:,.1f}/t<extra></extra>")
    fig.add_scatter(x=cs.need_month, y=cs.lock_later, name="Lock that month today",
                    line=dict(color="#2a78d6", width=2), marker=dict(size=8, line=dict(width=2, color=SURFACE)),
                    mode="lines+markers", hovertemplate="Lock later month: $%{y:,.1f}/t<extra></extra>")
    chart(style(fig, ytitle="$ per ton landed"))
    out = cs.drop(columns=["commodity"]).rename(columns={
        "need_month": "Needed in", "months_stored": "Months stored", "buy_now_origin": "Buy-now origin",
        "buy_now_landed": "Buy-now $/t", "carry_cost": "Carry $/t", "buy_now_and_store": "Store total $/t",
        "lock_origin": "Lock origin", "lock_later": "Lock $/t", "spread": "Spread $/t", "decision": "Decision",
        "saving_usd_t": "Saving $/t"})
    out["Decision"] = out["Decision"].str.replace("&", "and").str.replace("Lock later month now", "Lock later month")
    st.dataframe(out, hide_index=True, use_container_width=True, column_config={
        c: st.column_config.NumberColumn(format="%.2f")
        for c in ["Buy-now $/t", "Carry $/t", "Store total $/t", "Lock $/t", "Spread $/t", "Saving $/t"]})

# ------------------------------------------------------------------ backtest
with tab_bt:
    hist = _history()
    bt = backtest.run(hist, cfg, cargo_t=cargo)
    if bt.empty:
        st.info("Not enough historical contract data to run the backtest.")
    else:
        sm = backtest.summary(bt)
        first, last = bt.date.min().strftime("%b %Y"), bt.date.max().strftime("%b %Y")
        section(f"Historical check, {first} to {last}",
                "Each Friday, buying the nearby contract and storing is compared with locking the later contract, "
                "using only that day's prices. Both are lockable on the day, so there is no hindsight.")
        items = []
        for c, r in sm.iterrows():
            items.append((f"{c.title()} · cost of storing early", f"{r.avg_saving_vs_always_store_usd_t:,.1f} $/t",
                          f"{fmt_usd(r.avg_saving_vs_store_per_cargo_usd)} per cargo  ·  {int(r.decisions)} decisions", False))
        for c, r in sm.iterrows():
            items.append((f"{c.title()} · carry paid", f"{r.avg_pct_of_full_carry:.0f}%",
                          f"Best case {r.max_pct_of_full_carry:.0f}%  ·  break-even 100%", False))
        kpi_row(items[:4])
        lines = " ".join(f"<b>{c.title()}:</b> storing was the cheaper choice in {r.pct_store_wins:.0f}% of decisions."
                         for c, r in sm.iterrows())
        st.markdown(f'<div class="finding">{lines} Over this period the futures curve never paid enough to cover '
                    f'storage, interest and shrink, so locking forward was consistently cheaper than buying early.</div>',
                    unsafe_allow_html=True)

        section("Share of full carry paid by the futures curve", "Above 100% would favour buying now and storing.")
        fig = go.Figure()
        for c in cfg["commodities"]:
            s = bt[bt.commodity == c].groupby("date")["pct_of_full_carry"].mean()
            fig.add_scatter(x=s.index, y=s.values, name=c.title(), mode="markers",
                            marker=dict(size=8, color=COMMODITY_COLOR[c], line=dict(width=2, color=SURFACE)),
                            hovertemplate=f"{c.title()}: %{{y:.0f}}% of full carry<extra></extra>")
        fig.add_hline(y=100, line_dash="dot", line_color=INK_3, line_width=1,
                      annotation_text="Break-even for storing", annotation_position="top left",
                      annotation_font=dict(size=11, color=INK_3))
        chart(style(fig, ytitle="% of full carry", hover="closest"))
        with st.expander("Decision log and data coverage"):
            st.caption("Yahoo Finance no longer serves most expired contracts, so only the target months below have "
                       "history. With the company's own purchase records this becomes an exact backtest.")
            cov = bt.groupby(["commodity", "target"]).size().rename("Decisions").reset_index()
            cov.columns = ["Commodity", "Target month", "Decisions"]
            st.dataframe(cov, hide_index=True)
            st.dataframe(bt, hide_index=True, use_container_width=True)

# ------------------------------------------------------------------ assumptions
with tab_assume:
    section("Origins", "Premiums are USD/t over CBOT futures. Shipping months are comma-separated (1 = January); "
                       "leave empty if the origin does not offer that commodity.")
    rows = []
    for o, v in cfg["origins"].items():
        rows.append({"Origin": o, "Freight $/t": v["freight_usd_t"],
                     "Corn premium $/t": v["premium_usd_t"].get("corn"),
                     "Soy premium $/t": v["premium_usd_t"].get("soybeans"),
                     "Corn months": ",".join(map(str, v["available_months"].get("corn", []))),
                     "Soy months": ",".join(map(str, v["available_months"].get("soybeans", [])))})
    ed = st.data_editor(pd.DataFrame(rows), hide_index=True, use_container_width=True, disabled=["Origin"])
    section("Costs", "Percentages are of CFR or CIF value; storage and finance are also set in the sidebar.")
    cost_labels = {"insurance_pct_of_cfr": "Insurance % of CFR", "bank_lc_fee_pct": "Bank / LC fee %",
                   "import_duty_pct": "Import duty %", "port_and_discharge_usd_t": "Port & discharge $/t",
                   "storage_usd_t_month": "Storage $/t/month", "financing_rate_pct_year": "Interest % / year",
                   "shrink_pct_month": "Shrink % / month"}
    costs = st.data_editor(pd.DataFrame([cfg["costs"]]).rename(columns=cost_labels),
                           hide_index=True, use_container_width=True)
    if st.button("Apply assumptions", type="primary"):
        new = copy.deepcopy(cfg)
        for r in ed.to_dict("records"):
            o = new["origins"][r["Origin"]]
            o["freight_usd_t"] = float(r["Freight $/t"])
            for key, prem, mtxt in [("corn", r["Corn premium $/t"], r["Corn months"]),
                                    ("soybeans", r["Soy premium $/t"], r["Soy months"])]:
                mtxt = str(mtxt or "").strip()
                if pd.notna(prem) and mtxt:
                    o["premium_usd_t"][key] = float(prem)
                    o["available_months"][key] = [int(x) for x in mtxt.split(",") if x.strip()]
                else:
                    o["premium_usd_t"].pop(key, None)
                    o["available_months"].pop(key, None)
        vals = costs.iloc[0].tolist()
        new["costs"] = {k: float(v) for k, v in zip(cfg["costs"].keys(), vals)}
        st.session_state.cfg = new
        st.rerun()
    st.caption("Changes apply to this session. To make them permanent, edit config/assumptions.json.")

st.markdown('<div class="foot">Deterministic model: every figure uses prices lockable on the decision day. '
            'CBOT futures and USD/EGP via Yahoo Finance (delayed). Not an execution or trading system.</div>',
            unsafe_allow_html=True)
