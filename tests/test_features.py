"""Tests for supplier offers, crush margin, alerts and the assistant."""
import json
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from coverplanner import alerts, assistant, load_config, notify, offers
from coverplanner.crush import crush_table, import_parity
from coverplanner.landed import option_matrix
from coverplanner.optimizer import PlanInputs, optimise
from coverplanner.units import YM, quote_to_usd_t

START = YM(2027, 1)


@pytest.fixture
def cfg():
    return load_config()


def curves(slope=0.0, n=14):
    out = {"corn": {}, "soybeans": {}, "soymeal": {}, "soyoil": {}}
    for i in range(n):
        m = START.add(i)
        out["corn"][m] = 180 + slope * i
        out["soybeans"][m] = 460 + slope * i
        out["soymeal"][m] = 400.0
        out["soyoil"][m] = 1300.0
    return out


def offer_df(rows):
    return pd.DataFrame(rows, columns=offers.COLUMNS)


# ---------------------------------------------------------------- offers
def test_parse_good_and_bad_rows(cfg):
    df = offer_df([
        ["corn", "Black Sea", "2027-01", 25, 18, 2, "A", ""],
        ["Soy", "Brazil", "2027-02", 35, 39, None, "B", ""],
        ["wheat", "US Gulf", "2027-01", 20, 40, None, "C", ""],
        ["corn", "US Gulf", "2027-01", 900, 40, None, "D", ""],
        ["corn", "US Gulf", "2027-01", 30, 40, None, "E", "2020-01-01"],
    ])
    good, errs = offers.parse(df, cfg, today=date(2026, 12, 1))
    assert [o.supplier for o in good] == ["A", "B"]
    assert good[1].commodity == "soybeans" and good[0].max_cargoes == 2
    assert len(errs) == 3 and "Row 4" in errs[0] and "expired" in errs[2]


def test_missing_columns_reported(cfg):
    good, errs = offers.parse(pd.DataFrame({"commodity": ["corn"]}), cfg)
    assert not good and "Missing column" in errs[0]


def test_template_roundtrip(cfg):
    data = offers.template_xlsx(START, cfg)
    good, errs = offers.parse(offers.read_file("t.xlsx", data), cfg)
    assert good and not errs


def test_offers_replace_placeholders(cfg):
    of = [offers.Offer("corn", "Black Sea", START, 60.0, 20.0, None, "Q"),
          offers.Offer("corn", "Ukraine", START, 20.0, 20.0, 1, "U")]
    opts = [o for o in option_matrix(curves(), cfg, [START], of) if o.commodity == "corn"]
    bs = [o for o in opts if o.origin == "Black Sea"]
    assert len(bs) == 1 and bs[0].premium == 60.0 and bs[0].source == "offer: Q"
    assert any(o.origin == "Ukraine" for o in opts)                     # new origin allowed
    assert any(o.source == "placeholder" for o in opts)                 # others keep placeholders
    only = option_matrix(curves(), cfg, [START], of, offers_only=True)
    assert {o.origin for o in only} == {"Black Sea", "Ukraine"}


def test_offer_cargo_cap_respected(cfg):
    of = [offers.Offer("corn", "Ukraine", START.add(m), 0.0, 10.0, 1, "cheap") for m in range(6)]
    plan = optimise(curves(), cfg, PlanInputs.from_config(cfg, START), 50, offers=of)
    assert plan.status == "Optimal"
    uk = plan.purchases[plan.purchases.origin == "Ukraine"]
    assert not uk.empty and (uk.cargoes <= 1).all()


# ---------------------------------------------------------------- crush
def test_unit_conversions():
    assert quote_to_usd_t(100, "soymeal") == pytest.approx(110.23, abs=0.01)
    assert quote_to_usd_t(50, "soyoil") == pytest.approx(1102.31, abs=0.01)


def test_crush_margin_formula(cfg):
    t = crush_table(curves(), cfg, [START])
    r = t.iloc[0]
    cr = cfg["crush"]
    meal = import_parity(400, cr["products"]["soymeal"]["premium_usd_t"], cr["products"]["soymeal"]["freight_usd_t"], cfg)
    oil = import_parity(1300, cr["products"]["soyoil"]["premium_usd_t"], cr["products"]["soyoil"]["freight_usd_t"], cfg)
    expected = cr["plant_yield"]["soymeal"] * meal + cr["plant_yield"]["soyoil"] * oil - r.bean_landed - cr["processing_usd_t"]
    assert r.plant_margin == pytest.approx(expected)
    assert (r.plant_margin > 0) == (r.decision == "Crush imported beans")


def test_crush_flips_when_beans_expensive(cfg):
    c = curves()
    c["soybeans"] = {m: 900.0 for m in c["soybeans"]}
    assert crush_table(c, cfg, [START]).iloc[0].decision == "Import meal and oil directly"


# ---------------------------------------------------------------- alerts
def snap(cfg, c, fx=50.0):
    rows = [{"commodity": k, "contract": f"{m.year}-{m.month:02d}", "price_usd_t": v, "as_of": "2026-12-01"}
            for k, d in c.items() for m, v in d.items()]
    curve = pd.DataFrame(rows)
    return alerts.snapshot(curve, c, fx, cfg)


def test_first_run_and_no_change(cfg):
    s = snap(cfg, curves())
    assert alerts.diff(None, s, cfg)[0].startswith("First run")
    assert alerts.diff(s, s, cfg) == []
    assert "morning brief" in alerts.message(s, [])


def test_alerts_fire_on_price_move_and_flips(cfg):
    a = snap(cfg, curves())
    c = curves()
    c["corn"] = {m: v * 1.05 for m, v in c["corn"].items()}
    b = snap(cfg, c, fx=53.0)
    found = alerts.diff(a, b, cfg)
    assert any("Corn futures up" in x for x in found)
    assert any("USD/EGP moved" in x for x in found)
    c2 = curves()
    c2["soybeans"] = {m: 900.0 for m in c2["soybeans"]}
    assert any("crush decision flipped" in x for x in alerts.diff(a, snap(cfg, c2), cfg))


def test_message_chunks():
    text = "\n".join(f"line {i} " + "x" * 90 for i in range(200))
    parts = notify.chunks(text)
    assert len(parts) > 1 and all(len(p) <= notify.MAX_LEN for p in parts) and "".join(parts) == text + ""


# ---------------------------------------------------------------- assistant
@pytest.fixture
def ctx(cfg):
    rows = [{"commodity": k, "contract": f"{m.year}-{m.month:02d}", "price_usd_t": v, "as_of": "2026-12-01"}
            for k, d in curves().items() for m, v in d.items()]
    return assistant.Context(cfg, pd.DataFrame(rows), 50.0, [])


def test_offline_routing(ctx):
    assert assistant.answer_offline("what should we lock today?", ctx).startswith("Cheapest cover plan")
    assert "Mar 2027" in assistant.answer_offline("cost corn march", ctx)
    assert assistant.answer_offline("store soybeans", ctx).startswith("Soybeans: buy now")
    assert assistant.answer_offline("crush margin?", ctx).startswith("Crush margin")
    assert assistant.answer_offline("hello", ctx) == assistant.HELP


def test_claude_tool_loop_with_mock_api(ctx):
    httpx2 = pytest.importorskip("httpx2")
    import anthropic
    seen = []

    def handler(req):
        body = json.loads(req.content)
        seen.append((dict(req.headers), body))
        if len(seen) == 1:
            content = [{"type": "tool_use", "id": "tu_1", "name": "get_landed_costs",
                        "input": {"commodity": "corn", "arrival_month": "2027-03"}}]
            stop = "tool_use"
        else:
            tr = [b for b in body["messages"][-1]["content"] if b["type"] == "tool_result"][0]
            raw = tr["content"] if isinstance(tr["content"], str) else tr["content"][0]["text"]
            best = json.loads(raw)["origins"][0]
            content, stop = [{"type": "text", "text": f"{best['origin']} {best['landed_usd_t']}"}], "end_turn"
        return httpx2.Response(200, json={"id": f"m{len(seen)}", "type": "message", "role": "assistant",
                                          "model": body["model"], "content": content, "stop_reason": stop,
                                          "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})

    client = anthropic.Anthropic(api_key="test",
                                 http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))
    reply = assistant.ask_claude("cheapest corn for March?", ctx, client=client)
    expected = assistant.landed_costs(ctx, "corn", "2027-03")["origins"][0]
    assert reply == f"{expected['origin']} {expected['landed_usd_t']}"
    headers, body = seen[0]
    assert body["model"] == "claude-opus-5-5" and body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in headers.get("anthropic-beta", "")
    assert {t["name"] for t in body["tools"]} >= {"get_cover_plan", "get_crush_margin"}
