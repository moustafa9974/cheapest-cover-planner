"""Question-answering assistant over the deterministic engine.

Claude reads the question and writes the reply; every number comes from the
tools below, which call the same engine as the dashboard. Claude never
computes or guesses figures itself.

Without Claude credentials (ANTHROPIC_API_KEY or an `ant auth login` profile)
the assistant falls back to keyword commands, so the bot still works.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from . import DATA_DIR, backtest, load_config, offers as offers_mod
from .crush import crush_table
from .data import curve_dict, load_history, load_live
from .landed import option_matrix
from .optimizer import PlanInputs, baseline, carry_decisions, optimise
from .units import YM

SYSTEM = """You are the procurement assistant for an Egyptian corn and soybean importer.
You answer questions about the company's cheapest cover plan, landed costs, buy-now-or-lock decisions,
soybean crush margins and market prices.

Rules:
- Every number in your answer must come from a tool result in this conversation. Never estimate,
  forecast or invent figures. If no tool gives the answer, say so plainly.
- The engine is deterministic: it uses prices that can be locked today and never predicts prices.
  Do not make price forecasts.
- When a figure uses placeholder premiums or freight (source "placeholder"), say once that it is
  indicative until supplier offers are uploaded.
- Reply in the language of the question (Arabic or English).
- Keep replies short and readable in a chat app: plain text, short lines, no tables, no markdown headers.
- State units: USD per metric ton ($/t), tons, USD/EGP."""


@dataclass
class Context:
    cfg: dict
    curve: pd.DataFrame
    fx: float
    offers: list = field(default_factory=list)

    @property
    def curves(self):
        return curve_dict(self.curve)

    @property
    def start(self) -> YM:
        return YM.of(pd.Timestamp(self.curve.as_of.max()).date()).add(1)

    def inputs(self) -> PlanInputs:
        return PlanInputs.from_config(self.cfg, self.start)


def load_context(cfg: dict | None = None) -> Context:
    cfg = cfg or load_config()
    curve, fx, _ = load_live()
    offs = []
    for name in ("latest.xlsx", "latest.csv"):
        p: Path = DATA_DIR / "offers" / name
        if p.exists():
            offs, _errs = offers_mod.parse(offers_mod.read_file(p.name, p.read_bytes()), cfg)
            break
    return Context(cfg, curve, fx, offs)


def _month(s: str, ctx: Context) -> YM | None:
    s = (s or "").strip()
    if not s:
        return None
    if s[:3].isalpha():                      # "March", "mar 2027": match a planning month first
        yr = re.search(r"20\d\d", s)
        for m in ctx.inputs().month_list():
            if m.label().lower()[:3] == s.lower()[:3] and (not yr or str(m.year) == yr.group(0)):
                return m
    try:
        ts = pd.to_datetime(s if re.match(r"^\d{4}-\d{1,2}$", s) is None else s + "-01")
        if ts.year >= 2000:
            return YM(ts.year, ts.month)
    except (ValueError, TypeError):
        pass
    for m in ctx.inputs().month_list():
        if m.label().lower().startswith(s.lower()[:3]):
            return m
    return None


# ---------------------------------------------------------------- deterministic tool bodies
def market(ctx: Context) -> dict:
    fronts = {}
    for com, sub in ctx.curve.sort_values("contract").groupby("commodity"):
        r = sub.iloc[0]
        fronts[com] = {"contract": r.contract, "usd_per_t": round(float(r.price_usd_t), 2)}
    return {"as_of": str(ctx.curve.as_of.max()), "usd_egp": round(ctx.fx, 2), "front_month_futures": fronts}


def cover_plan(ctx: Context) -> dict:
    inp = ctx.inputs()
    plan = optimise(ctx.curves, ctx.cfg, inp, ctx.fx, offers=ctx.offers)
    if plan.status != "Optimal":
        return {"status": plan.status, "note": "No feasible plan with current settings."}
    usual = baseline(ctx.curves, ctx.cfg, inp, ctx.fx, offers=ctx.offers)
    sharp = baseline(ctx.curves, ctx.cfg, inp, ctx.fx, cheapest=True, offers=ctx.offers)
    return {
        "months": [m.label() for m in inp.month_list()],
        "purchases": [{"arrival": r.arrival, "commodity": r.commodity, "origin": r.origin,
                       "cargoes": int(r.cargoes), "tons": float(r.tons), "landed_usd_t": round(float(r.landed_usd_t), 2),
                       "source": r.source} for r in plan.purchases.itertuples()],
        "total_cost_usd": round(plan.cost["net_cost_usd"]),
        "saving_vs_usual_origin_usd": round(usual.cost["net_cost_usd"] - plan.cost["net_cost_usd"]),
        "saving_vs_cheapest_origin_buyer_usd": round(sharp.cost["net_cost_usd"] - plan.cost["net_cost_usd"]),
        "usual_origin": ctx.cfg["operations"]["baseline_origin"],
        "usd_egp": round(ctx.fx, 2),
    }


def landed_costs(ctx: Context, commodity: str, arrival_month: str) -> dict:
    com = "soybeans" if commodity.lower().startswith("soy") else commodity.lower()
    m = _month(arrival_month, ctx) or ctx.start
    opts = [o for o in option_matrix(ctx.curves, ctx.cfg, [m], ctx.offers) if o.commodity == com]
    if not opts:
        return {"note": f"No {com} options priced for {m.label()}."}
    return {"commodity": com, "arrival": m.label(), "usd_egp": round(ctx.fx, 2), "origins": [
        {"origin": o.origin, "landed_usd_t": round(o.total, 2), "landed_egp_t": round(o.total * ctx.fx),
         "futures": round(o.futures, 2), "premium": o.premium, "freight": o.freight,
         "cbot_contract": o.contract.label(), "source": o.source}
        for o in sorted(opts, key=lambda o: o.total)]}


def store_or_lock(ctx: Context, commodity: str) -> dict:
    com = "soybeans" if commodity.lower().startswith("soy") else commodity.lower()
    cd = carry_decisions(ctx.curves, ctx.cfg, ctx.inputs().month_list(), ctx.offers)
    cd = cd[cd.commodity == com]
    return {"commodity": com, "rule": "buy now and store only if the later price exceeds storage+interest+shrink",
            "months": [{"need_month": r.need_month, "decision": r.decision, "saving_usd_t": round(float(r.saving_usd_t), 2),
                        "buy_now_and_store_usd_t": round(float(r.buy_now_and_store), 2),
                        "lock_later_usd_t": round(float(r.lock_later), 2)} for r in cd.itertuples()]}


def crush(ctx: Context) -> dict:
    t = crush_table(ctx.curves, ctx.cfg, ctx.inputs().month_list(), ctx.offers)
    return {"note": "Plant margin per ton of beans; meal/oil premiums, freight, yields and processing are placeholders.",
            "months": [{"month": r.month, "decision": r.decision, "plant_margin_usd_t": round(float(r.plant_margin), 2),
                        "board_crush_usd_t": round(float(r.board_crush), 2),
                        "margin_per_cargo_usd": round(float(r.margin_per_cargo)),
                        "meal_saving_vs_import_usd_t": round(float(r.meal_saving_vs_import), 2)} for r in t.itertuples()]}


def backtest_summary(ctx: Context) -> dict:
    sm = backtest.summary(backtest.run(load_history(), ctx.cfg))
    return {"what": "Past Fridays: cost of 'buy now and store' vs 'lock forward', same-day prices only",
            "by_commodity": {c: {"decisions": int(r.decisions), "pct_store_won": round(float(r.pct_store_wins), 1),
                                 "avg_cost_of_storing_early_usd_t": round(float(r.avg_saving_vs_always_store_usd_t), 2),
                                 "avg_pct_of_full_carry_paid": round(float(r.avg_pct_of_full_carry), 1),
                                 "period": f"{r.first_day} to {r.last_day}"} for c, r in sm.iterrows()}}


# ---------------------------------------------------------------- Claude path
def claude_available() -> bool:
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or os.environ.get("ANTHROPIC_PROFILE"):
        return True
    return (Path.home() / ".config" / "anthropic").exists()


def _tools(ctx: Context):
    from anthropic import beta_tool

    @beta_tool
    def get_market() -> str:
        """Latest front-month futures prices (USD per metric ton) for corn, soybeans, soybean meal and oil, plus USD/EGP."""
        return json.dumps(market(ctx))

    @beta_tool
    def get_cover_plan() -> str:
        """The optimal purchase plan for the planning horizon: what to lock, from which origin, arriving which month,
        plus total cost and savings versus two benchmark buying habits."""
        return json.dumps(cover_plan(ctx))

    @beta_tool
    def get_landed_costs(commodity: str, arrival_month: str) -> str:
        """Landed cost per ton delivered to Egypt for every available origin in one arrival month.

        Args:
            commodity: corn or soybeans.
            arrival_month: month the cargo arrives, e.g. 2027-03 or March 2027.
        """
        return json.dumps(landed_costs(ctx, commodity, arrival_month))

    @beta_tool
    def get_store_or_lock(commodity: str) -> str:
        """For each upcoming month: is it cheaper to buy now and store, or lock that month's price today?

        Args:
            commodity: corn or soybeans.
        """
        return json.dumps(store_or_lock(ctx, commodity))

    @beta_tool
    def get_crush_margin() -> str:
        """Soybean crush margin per month: crush imported beans or import meal and oil directly."""
        return json.dumps(crush(ctx))

    @beta_tool
    def get_backtest_summary() -> str:
        """Historical check of buy-now-and-store versus lock-forward using only same-day prices."""
        return json.dumps(backtest_summary(ctx))

    return [get_market, get_cover_plan, get_landed_costs, get_store_or_lock, get_crush_margin, get_backtest_summary]


def ask_claude(question: str, ctx: Context, client=None) -> str:
    import anthropic

    a = ctx.cfg.get("assistant", {})
    client = client or anthropic.Anthropic()
    runner = client.beta.messages.tool_runner(
        model=a.get("model", "claude-opus-5-5"),
        max_tokens=int(a.get("max_tokens", 4000)),
        system=SYSTEM,
        tools=_tools(ctx),
        messages=[{"role": "user", "content": question}],
        output_config={"effort": a.get("effort", "low")},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        max_iterations=8,
    )
    final = runner.until_done()
    if final.stop_reason == "refusal":
        return "I can't help with that request. Ask about the cover plan, landed costs, store-or-lock or crush margin."
    text = "\n".join(b.text for b in final.content if b.type == "text").strip()
    return text or "I couldn't produce an answer. Try rephrasing the question."


# ---------------------------------------------------------------- keyword fallback
HELP = ("Ask me about:\n- plan: what to lock today\n- cost corn March: landed cost by origin\n"
        "- store corn: buy now and store, or lock later\n- crush: soybean crush margin\n"
        "- market: latest prices\n- backtest: historical check")


def answer_offline(question: str, ctx: Context) -> str:
    q = question.lower().strip()
    com = "soybeans" if re.search(r"soy|صويا", q) else "corn"
    if re.search(r"plan|what should|buy|lock today|خطة|شراء", q):
        d = cover_plan(ctx)
        if "purchases" not in d:
            return d.get("note", "No plan available.")
        lines = ["Cheapest cover plan:"]
        lines += [f"- {p['arrival']}: {p['cargoes']} x {p['commodity']} from {p['origin']} at ${p['landed_usd_t']:,.1f}/t"
                  for p in d["purchases"]]
        lines.append(f"Saving vs cheapest-origin buyer: ${d['saving_vs_cheapest_origin_buyer_usd']:,}")
        return "\n".join(lines)
    if re.search(r"crush|meal|oil|كسب|عصر", q):
        d = crush(ctx)
        lines = ["Crush margin (per ton of beans):"]
        lines += [f"- {m['month']}: {m['decision']}, ${m['plant_margin_usd_t']:,.1f}/t" for m in d["months"]]
        return "\n".join(lines + [d["note"]])
    if re.search(r"store|storage|carry|lock later|تخزين", q):
        d = store_or_lock(ctx, com)
        lines = [f"{com.title()}: buy now and store, or lock later?"]
        lines += [f"- {m['need_month']}: {m['decision']} (saves ${m['saving_usd_t']:,.1f}/t)" for m in d["months"]]
        return "\n".join(lines)
    if re.search(r"cost|landed|price of|تكلفة", q):
        mm = re.search(r"(20\d\d-\d{1,2}|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*", q)
        d = landed_costs(ctx, com, mm.group(0) if mm else "")
        if "origins" not in d:
            return d["note"]
        lines = [f"{com.title()} landed cost, {d['arrival']} arrival:"]
        lines += [f"- {o['origin']}: ${o['landed_usd_t']:,.1f}/t (EGP {o['landed_egp_t']:,})" for o in d["origins"]]
        return "\n".join(lines)
    if re.search(r"backtest|history|past", q):
        d = backtest_summary(ctx)["by_commodity"]
        return "\n".join(f"- {c.title()}: storing early cost ${v['avg_cost_of_storing_early_usd_t']:.1f}/t on average; "
                         f"storing won {v['pct_store_won']:.0f}% of {v['decisions']} decisions ({v['period']})."
                         for c, v in d.items())
    if re.search(r"market|price|سعر|أسعار", q):
        d = market(ctx)
        lines = [f"Prices as of {d['as_of']}:"]
        lines += [f"- {c.title()} {v['contract']}: ${v['usd_per_t']:,.1f}/t" for c, v in d["front_month_futures"].items()]
        return "\n".join(lines + [f"- USD/EGP: {d['usd_egp']}"])
    return HELP


# ---------------------------------------------------------------- Gemini (free tier) path
TOOL_SPECS = [
    ("get_market", "Latest front-month futures prices (USD/t) for corn, soybeans, meal, oil and USD/EGP.", {}),
    ("get_cover_plan", "The optimal purchase plan: what to lock, origin, arrival month, total cost and savings.", {}),
    ("get_landed_costs", "Landed cost per ton delivered to Egypt for every origin in one arrival month.",
     {"commodity": "corn or soybeans", "arrival_month": "e.g. 2027-03 or March 2027"}),
    ("get_store_or_lock", "Per month: is it cheaper to buy now and store, or lock that month's price today?",
     {"commodity": "corn or soybeans"}),
    ("get_crush_margin", "Soybean crush margin per month: crush imported beans or import meal and oil.", {}),
    ("get_backtest_summary", "Historical check of buy-now-and-store versus lock-forward, same-day prices only.", {}),
]

# Never sent to a free-tier model: supplier names and negotiated quote components.
PRIVATE_KEYS = {"premium", "freight", "source", "supplier", "premium_usd_t", "freight_usd_t"}


def redact(obj):
    if isinstance(obj, dict):
        return {k: redact(v) for k, v in obj.items() if k not in PRIVATE_KEYS}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    return obj


def run_tool(name: str, args: dict, ctx: Context) -> dict:
    a = args or {}
    fns = {
        "get_market": lambda: market(ctx),
        "get_cover_plan": lambda: cover_plan(ctx),
        "get_landed_costs": lambda: landed_costs(ctx, str(a.get("commodity", "corn")), str(a.get("arrival_month", ""))),
        "get_store_or_lock": lambda: store_or_lock(ctx, str(a.get("commodity", "corn"))),
        "get_crush_margin": lambda: crush(ctx),
        "get_backtest_summary": lambda: backtest_summary(ctx),
    }
    return fns[name]() if name in fns else {"error": f"unknown tool {name}"}


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _nums(text: str) -> list[float]:
    out = []
    for n in _NUM.findall(text or ""):
        try:
            out.append(float(n.replace(",", "")))
        except ValueError:
            pass
    return out


def unsupported_numbers(reply: str, tool_text: str, question: str = "") -> set[float]:
    """Numbers in the reply that no tool returned. Ignores years, day/month-sized integers and
    numbers from the question; accepts tool numbers rounded to 1 decimal or to whole units,
    and values shown in millions/thousands."""
    allowed = set()
    for f in _nums(tool_text) + _nums(question):
        for v in (f, f / 1e6, f / 1e3):
            allowed |= {round(v, 2), round(v, 1), float(round(v))}
    bad = set()
    for f in _nums(reply):
        if (f == int(f) and f <= 31) or (f == int(f) and 2000 <= f <= 2100):
            continue
        if round(f, 2) not in allowed and round(f, 1) not in allowed and float(round(f)) not in allowed:
            bad.add(f)
    return bad


def gemini_key() -> str | None:
    return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")


def ask_gemini(question: str, ctx: Context, client=None, max_rounds: int = 4) -> str:
    """Free-tier path. Gemini picks tools and words the answer; supplier names and quote
    components are stripped before anything is sent; any number in the reply that the
    engine did not produce makes the app return the engine's direct answer instead."""
    from google import genai
    from google.genai import types

    model = ctx.cfg.get("assistant", {}).get("gemini_model", "gemini-3.5-flash-lite")
    client = client or genai.Client(api_key=gemini_key())
    decls = [types.FunctionDeclaration(
        name=n, description=d,
        parameters_json_schema={"type": "object",
                                "properties": {k: {"type": "string", "description": v} for k, v in p.items()},
                                "required": list(p)}) for n, d, p in TOOL_SPECS]
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM + "\nCopy numbers exactly as the tools return them.",
        tools=[types.Tool(function_declarations=decls)],
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        temperature=0,
    )
    contents = [types.Content(role="user", parts=[types.Part.from_text(text=question)])]
    tool_text = ""
    for _ in range(max_rounds):
        resp = client.models.generate_content(model=model, contents=contents, config=config)
        calls = resp.function_calls or []
        if not calls:
            reply = (resp.text or "").strip()
            if not tool_text or not reply or unsupported_numbers(reply, tool_text, question):
                return answer_offline(question, ctx)
            return reply
        contents.append(resp.candidates[0].content)
        parts = []
        for c in calls:
            data = redact(run_tool(c.name, dict(c.args or {}), ctx))
            tool_text += json.dumps(data)
            parts.append(types.Part.from_function_response(name=c.name, response={"result": data}))
        contents.append(types.Content(role="user", parts=parts))
    return answer_offline(question, ctx)


# ---------------------------------------------------------------- routing
def mode() -> str:
    """Which brain answers: 'claude' (paid API), 'gemini' (free tier) or 'commands' (no AI)."""
    if claude_available():
        return "claude"
    return "gemini" if gemini_key() else "commands"


def answer(question: str, ctx: Context | None = None) -> tuple[str, str]:
    """Returns (reply, mode actually used)."""
    ctx = ctx or load_context()
    if claude_available():
        import anthropic
        try:
            return ask_claude(question, ctx), "claude"
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.APIConnectionError):
            pass  # fall through to the free options
    if gemini_key():
        from google.genai import errors as gerr
        try:
            return ask_gemini(question, ctx), "gemini"
        except gerr.APIError as e:
            note = ("Gemini free-tier limit reached; showing the engine's direct answer." if e.code == 429
                    else "Gemini unavailable; showing the engine's direct answer.")
            return answer_offline(question, ctx) + "\n(" + note + ")", "commands"
        except Exception:  # noqa: BLE001 - network or SDK hiccup: never block an answer
            return answer_offline(question, ctx) + "\n(Gemini unreachable; showing the engine's direct answer.)", "commands"
    return answer_offline(question, ctx), "commands"
