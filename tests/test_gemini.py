"""Gemini free-tier assistant: tool loop, privacy redaction and the number check."""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from coverplanner import assistant, load_config, offers
from coverplanner.units import YM

types = pytest.importorskip("google.genai.types")
START = YM(2027, 1)


@pytest.fixture
def ctx():
    cfg = load_config()
    rows = []
    for i in range(14):
        m = START.add(i)
        for k, v in {"corn": 180.0, "soybeans": 460.0, "soymeal": 400.0, "soyoil": 1300.0}.items():
            rows.append({"commodity": k, "contract": f"{m.year}-{m.month:02d}", "price_usd_t": v, "as_of": "2026-12-01"})
    of = [offers.Offer("corn", "Black Sea", START.add(2), 31.0, 19.0, 2, "Secret Trader LLC")]
    return assistant.Context(cfg, pd.DataFrame(rows), 50.0, of)


def fn_call(name, args):
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(
        role="model", parts=[types.Part(function_call=types.FunctionCall(name=name, args=args))]))])


def text(t):
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(
        role="model", parts=[types.Part.from_text(text=t)]))])


class FakeModels:
    def __init__(self, script):
        self.script, self.calls = script, []

    def generate_content(self, *, model, contents, config):
        self.calls.append({"model": model, "contents": list(contents), "config": config})
        return self.script(len(self.calls), contents)


class FakeClient:
    def __init__(self, script):
        self.models = FakeModels(script)


def sent_tool_payloads(client):
    out = []
    for call in client.models.calls:
        for c in call["contents"]:
            for p in c.parts or []:
                if p.function_response is not None:
                    out.append(p.function_response.response)
    return out


def test_correct_reply_passes_and_private_fields_never_sent(ctx):
    best = assistant.landed_costs(ctx, "corn", "2027-03")["origins"][0]

    def script(n, contents):
        if n == 1:
            return fn_call("get_landed_costs", {"commodity": "corn", "arrival_month": "2027-03"})
        return text(f"Cheapest corn for March 2027 is {best['origin']} at ${best['landed_usd_t']}/t.")

    client = FakeClient(script)
    reply = assistant.ask_gemini("cheapest corn March?", ctx, client=client)
    assert reply.startswith("Cheapest corn for March 2027 is")
    payload = json.dumps(sent_tool_payloads(client))
    assert "Secret Trader" not in payload and '"premium"' not in payload and '"freight"' not in payload
    cfg = client.models.calls[0]["config"]
    assert client.models.calls[0]["model"] == "gemini-3.5-flash-lite"
    assert cfg.automatic_function_calling.disable is True
    assert {d.name for d in cfg.tools[0].function_declarations} >= {"get_cover_plan", "get_crush_margin"}


def test_hallucinated_number_falls_back_to_engine(ctx):
    def script(n, contents):
        if n == 1:
            return fn_call("get_landed_costs", {"commodity": "corn", "arrival_month": "2027-03"})
        return text("Cheapest corn is Black Sea at $199.99/t.")      # not an engine number

    reply = assistant.ask_gemini("cheapest corn March?", ctx, client=FakeClient(script))
    assert reply == assistant.answer_offline("cheapest corn March?", ctx)


def test_answer_without_tools_falls_back(ctx):
    reply = assistant.ask_gemini("what is the plan?", ctx, client=FakeClient(lambda n, c: text("Buy lots of corn.")))
    assert reply == assistant.answer_offline("what is the plan?", ctx)


def test_number_check_rules():
    tools = json.dumps({"landed_usd_t": 243.67, "total_cost_usd": 287392004, "usd_egp": 54.79})
    assert not assistant.unsupported_numbers("Black Sea at $243.67/t, or about $243.7/t", tools)
    assert not assistant.unsupported_numbers("Total about $287.39M for March 2027, 3 cargoes", tools)
    assert assistant.unsupported_numbers("Black Sea at $250.10/t", tools) == {250.1}


def test_mode_routing(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(assistant, "claude_available", lambda: False)
    assert assistant.mode() == "commands"
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    assert assistant.mode() == "gemini"
