"""Time-of-day / weather suggestions: pure rules, REST, MCP tool, and Genie integration."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.services import context
from tests.conftest import auth, make_token
from tests.test_agent import Chat
from tests.test_mcp import call, mcp_client

IST = ZoneInfo("Asia/Kolkata")


@pytest.mark.parametrize("hh,mm,slot", [(7, 0, "breakfast"), (12, 30, "lunch"), (13, 0, "lunch"), (16, 0, "snacks"),
                                        (20, 0, "dinner"), (23, 30, "late_night"), (2, 0, "late_night")])
def test_time_slots(hh, mm, slot):
    assert context.time_slot(datetime(2026, 12, 21, hh, mm, tzinfo=IST)) == slot


@pytest.mark.parametrize("temp,precip,code,cond", [(24, 1.0, 61, "rainy"), (24, 0, 95, "rainy"), (36, 0, 0, "hot"),
                                                   (14, 0, 1, "cold"), (25, 0, 2, "pleasant"), (None, None, None, "pleasant")])
def test_weather_classification(temp, precip, code, cond):
    assert context.classify(temp, precip, code) == cond


def test_rest_suggestions_respect_safety_and_weather(http):
    tok = make_token(http, diet="veg", allergens=["peanut", "dairy"], budget=500)
    r = http.get("/api/suggestions", headers=auth(tok)).json()
    assert r["time_slot"] == "lunch" and r["weather"]["condition"] == "rainy" and "rainy" in r["headline"]
    assert r["suggestions"] and r["prompts"][0].startswith("Vada pav")
    from tests.test_security import code  # noqa: F401  (import keeps security helpers shared)
    for d in r["suggestions"]:
        assert d["diet"] == "veg" and d["allergens"] is not None
        assert not {"peanut", "dairy"} & set(d["allergens"]) and d["price"] <= 500
        assert not d["restaurant_id"].startswith("FX-")      # never suggest test fixtures
    assert len({d["restaurant_id"] for d in r["suggestions"]}) == len(r["suggestions"])
    assert any("rainy" in d["reason"] for d in r["suggestions"])
    assert http.get("/api/suggestions").status_code == 401


async def test_mcp_suggest_dishes(server, http):
    tok = make_token(http, diet="jain", budget=600)
    async with mcp_client(server, tok) as c:
        out = await call(c, "suggest_dishes", {"limit": 4})
        assert out["ok"] and out["result"]["applied_diet"] == "jain"
        assert all(d["diet"] == "veg" for d in out["result"]["suggestions"])


def test_genie_browse_uses_suggestions_and_clarify_has_hint(http):
    tok = make_token(http, diet="veg", budget=500)
    c = Chat(http, tok)
    d = c.say("What should I eat?")
    assert d["tools"] == ["suggest_dishes"] and d["cards"][0]["type"] == "options" and d["awaiting"] is None
    d = c.say("add option 1")
    assert d["awaiting"] == "approval"
    d2 = Chat(http, make_token(http)).say("I'm hungry")
    assert d2["tools"] == [] and d2["awaiting"] == "clarify" and "Rainy" in d2["reply"]
    d3 = Chat(http, make_token(http)).say("aaj kya khaun")
    assert d3["tools"] == ["suggest_dishes"] and "Ye try kijiye" in d3["reply"]
