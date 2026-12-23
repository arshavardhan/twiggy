"""Genie agent tests: deterministic NLU units, live multi-turn conversations through /api/genie/chat (which
uses MCP over HTTP), and the LLM code path with an injected fake model."""
import pytest

from app.agent import nlu
from app.db import session_scope
from tests.conftest import auth, make_token


# ------------------------------------------------------------------------------ NLU units
def H(text, **state):
    return nlu.heuristic_intent(text, state)


def test_intent_extraction_full_request():
    i = H("Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian.")
    assert i.action == "search" and i.order_now
    assert i.spice == "spicy" and i.budget == 300 and i.max_eta_minutes == 30
    assert i.exclude_allergens == ["peanut"] and i.diet == "veg"


@pytest.mark.parametrize("text,field,value", [
    ("find me south indian food under 250", "cuisine", "south indian"),
    ("I want two biryanis", "quantity", 2),
    ("jain food please", "diet", "jain"),
    ("I'm allergic to milk and cashews", "exclude_allergens", ["dairy", "tree_nut"]),
    ("no peanuts or sesame please", "exclude_allergens", ["other:sesame", "peanut"]),
    ("order 10 paneer biryanis for the office", "quantity", 10),
    ("chicken biryani for two", "quantity", 2),
    ("lunch in new delhi", "city", "New Delhi"),
    ("something not spicy within 45 mins", "spice", "mild"),
    ("gluten-free pasta", "exclude_allergens", ["gluten"]),
    ("chicken biryani in hyderabad", "city", "Hyderabad"),
    ("show me non veg options", "query", "chicken"),
])
def test_slot_extraction(text, field, value):
    assert getattr(H(text), field) == value


def test_multiturn_actions():
    cart = [{"dish_id": "d1", "name": "Paneer Tikka Masala", "quantity": 1, "spice_level": 2}]
    cands = [{"dish_id": "d1", "name": "Paneer Tikka Masala", "price": 200, "restaurant_name": "X"},
             {"dish_id": "d2", "name": "Veg Pulao", "price": 150, "restaurant_name": "Y"}]
    assert H("Make it two", cart_items=cart, last_dish_id="d1").model_dump(include={"action", "quantity"}) == \
        {"action": "set_quantity", "quantity": 2}
    s = H("Swap the paneer for something less spicy", cart_items=cart)
    assert s.action == "swap" and s.target == "paneer" and s.spice == "less_spicy"
    assert H("add option 2", candidates=cands).option_index == 2
    assert H("the second one", candidates=cands).action == "select"
    assert H("one more", cart_items=cart, last_dish_id="d1").quantity_delta == 1
    assert H("remove the paneer", cart_items=cart).action == "remove"
    assert H("where is my order").action == "track"
    assert H("cancel my order", last_order_id="x").action == "cancel_order"
    assert H("no", awaiting="approval").action == "decline"


def test_vague_request_is_search_without_slots():
    i = H("I'm hungry")
    assert i.action == "search" and not any([i.query, i.cuisine, i.spice, i.budget])


@pytest.mark.parametrize("text", ["Yes, place the order", "Confirm my order", "Go ahead", "yes", "place order",
                                  "yes please", "Yes place it", "confirm", "haan order kar do"])
def test_approval_positive(text):
    assert nlu.approval_verdict(text)


@pytest.mark.parametrize("text", ["ok", "looks good", "hmm", "sure, but make it two", "yes but swap the paneer",
                                  "maybe", "wait", "don't place the order", "add another one", "no",
                                  "Order something spicy under 300", "cool", "fine", "yes, and add a dessert",
                                  "can you place the order with less spice"])
def test_approval_negative(text):
    assert not nlu.approval_verdict(text)


def test_high_value_ack():
    assert nlu.high_value_ack_verdict("confirm ₹2,350", 2350)
    assert nlu.high_value_ack_verdict("yes, confirm the amount", 2350)
    assert not nlu.high_value_ack_verdict("yes", 2350)
    assert not nlu.high_value_ack_verdict("confirm ₹2,000", 2350)


# ------------------------------------------------------------------------------ live conversations
class Chat:
    def __init__(self, http, tok):
        self.http, self.tok, self.cid = http, tok, None

    def say(self, msg):
        r = self.http.post("/api/genie/chat", json={"message": msg, "conversation_id": self.cid, "stream": False},
                           headers=auth(self.tok))
        assert r.status_code == 200, r.text
        d = r.json()
        self.cid = d["conversation_id"]
        d["tools"] = [t["tool"] for t in d["trace"]]
        return d


def orders_of(http, tok):
    return http.get("/api/orders", headers=auth(tok)).json()["orders"]


def test_order_request_never_places_without_approval(http):
    # feasible in Delhi (in Hyderabad no dish meets all four constraints — see test_infeasible_request_is_honest)
    tok = make_token(http, diet="veg", allergens=["peanut"], budget=500, city="Delhi")
    c = Chat(http, tok)
    d = c.say("Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian.")
    assert "place_order" not in d["tools"] and d["awaiting"] == "approval"
    assert d["tools"][0] == "search_restaurants" and "preview_order" in d["tools"]
    cart = http.get("/api/cart", headers=auth(tok)).json()
    assert cart["total"] <= 300 and all(i["diet"] == "veg" and "peanut" not in i["allergens"] for i in cart["items"])
    assert all(i["spice_level"] >= 3 for i in cart["items"])          # "spicy" on the dataset's 0-5 scale
    assert cart["estimated_delivery_minutes"] <= 30
    for vague in ("ok", "looks good", "sounds nice"):
        d = c.say(vague)
        assert "place_order" not in d["tools"]
    assert orders_of(http, tok) == []
    d = c.say("Yes, place the order")
    assert d["tools"] == ["place_order"] and len(orders_of(http, tok)) == 1


def test_multiturn_quantity_swap_and_fresh_confirmation(http):
    tok = make_token(http, diet="veg", budget=2000)
    c = Chat(http, tok)
    d = c.say("Find vegetarian food with some spice")
    assert len(d["cards"][0]["data"]) >= 1 and d["awaiting"] is None
    d = c.say("add option 1")
    first_conf = d["pending_confirmation"]["id"]
    d = c.say("Make it two")
    cart = http.get("/api/cart", headers=auth(tok)).json()
    assert cart["items"][0]["quantity"] == 2
    assert d["pending_confirmation"]["id"] != first_conf       # fresh preview after modification
    spicy_before = cart["items"][0]["spice_level"]
    name_before = cart["items"][0]["name"]
    d = c.say(f"Swap the {name_before.split()[0].lower()} for something less spicy")
    cart = http.get("/api/cart", headers=auth(tok)).json()
    if spicy_before and spicy_before > 0 and "Swapped" in d["reply"]:
        assert cart["items"][0]["name"] != name_before
        assert (cart["items"][0]["spice_level"] or 0) < spicy_before
        assert cart["items"][0]["quantity"] == 2               # quantity carried over
    assert orders_of(http, tok) == []


def test_modification_reply_is_not_approval(http):
    tok = make_token(http, diet="nonveg", budget=3000)
    c = Chat(http, tok)
    c.say("order chicken biryani")
    d = c.say("yes but make it two")
    assert "place_order" not in d["tools"]
    assert orders_of(http, tok) == []


def test_clarifying_question_once(http):
    tok = make_token(http)
    c = Chat(http, tok)
    d = c.say("I'm hungry")
    assert d["tools"] == [] and d["awaiting"] == "clarify" and "?" in d["reply"]
    d = c.say("south indian under 300")
    assert d["tools"][0] == "search_restaurants" and d["awaiting"] != "clarify"


def test_no_clarification_when_clear(http):
    tok = make_token(http)
    d = Chat(http, tok).say("Find paneer dishes under ₹400")
    assert d["tools"][0] == "search_restaurants"


def test_decline_keeps_cart(http):
    tok = make_token(http, diet="nonveg", budget=3000)
    c = Chat(http, tok)
    c.say("order a dosa")
    d = c.say("no")
    assert d["awaiting"] is None and not http.get("/api/cart", headers=auth(tok)).json()["is_empty"]
    d = c.say("yes, place the order")   # nothing pending any more -> must not place
    assert "place_order" not in d["tools"] and orders_of(http, tok) == []


def test_high_value_needs_two_confirmations(http):
    tok = make_token(http, diet="nonveg", budget=50000)
    c = Chat(http, tok)
    d = c.say("find biryani")
    opt = d["cards"][0]["data"][0]
    q = min(20, 2100 // opt["price"] + 1)
    c.say("add option 1")
    d = c.say(f"make it {q}")
    total = d["pending_confirmation"]["total"]
    assert total > 2000
    d = c.say("yes, place the order")
    assert "place_order" not in d["tools"] and d["awaiting"] == "hv_ack"
    d = c.say("yes")
    assert "place_order" not in d["tools"]
    d = c.say(f"confirm ₹{total}")
    assert d["tools"] == ["place_order"] and len(orders_of(http, tok)) == 1


def test_conversation_state_persists_and_is_private(http):
    a, b = make_token(http), make_token(http)
    c = Chat(http, a)
    c.say("find dosa under 300")
    r = http.get(f"/api/genie/conversations/{c.cid}", headers=auth(a)).json()
    assert len(r["messages"]) == 2 and r["messages"][1]["trace"]
    assert http.get(f"/api/genie/conversations/{c.cid}", headers=auth(b)).status_code == 404
    r = http.post("/api/genie/chat", json={"message": "add option 1", "conversation_id": c.cid, "stream": False},
                  headers=auth(b))
    assert r.status_code == 404


def test_streaming_events(http):
    tok = make_token(http)
    with http.stream("POST", "/api/genie/chat", json={"message": "find dosa under 300"}, headers=auth(tok)) as r:
        events = [l[6:] for l in r.iter_lines() if l.startswith("data: ")]
    import json
    types_ = [json.loads(e)["type"] for e in events]
    assert types_[0] == "conversation" and "tool_start" in types_ and "tool_end" in types_
    assert "token" in types_ and types_[-1] == "done"


# ------------------------------------------------------------------------------ LLM path (fake model)
class FakeStructured:
    def __init__(self, intent):
        self.intent = intent

    async def ainvoke(self, msgs):
        from langchain_core.messages import AIMessage
        raw = AIMessage(content="{}", usage_metadata={"input_tokens": 120, "output_tokens": 30, "total_tokens": 150})
        return {"raw": raw, "parsed": self.intent, "parsing_error": None}


class FakeLLM:
    def __init__(self, intents):
        self.intents = list(intents)

    def with_structured_output(self, schema, include_raw=False):
        return FakeStructured(self.intents.pop(0))


async def test_llm_path_usage_and_cannot_approve(server, http):
    from app.agent.graph import run_turn
    from app.agent.llm import Usage
    from app.agent.mcp_client import GenieMCP
    from app.services import auth as auth_svc
    tok = make_token(http, diet="veg", allergens=["peanut"], budget=600)
    async with session_scope() as s:
        user = await auth_svc.resolve_token(s, tok)
        uid = user.id
    intents = [nlu.TurnIntent(action="search", order_now=True, query="dosa", budget=400,
                              exclude_allergens=[]),          # LLM forgot "no dairy"; rules must keep it
               nlu.TurnIntent(action="approve")]              # LLM claims approval for a vague message
    usage = Usage()
    rt = {"llm": FakeLLM(intents), "usage": usage, "model": "gemini-2.5-flash", "user_id": uid,
          "profile": {"diet": "veg", "allergens": ["peanut"], "city": "Hyderabad", "default_budget": 600}}
    async with GenieMCP(tok, "llm-test", url=f"{server}/mcp/") as m:
        rt["mcp"] = m
        st = await run_turn({}, "order a dosa under 400, no dairy", rt)
        assert "dairy" in st["constraints"]["exclude_allergens"]
        assert st["awaiting"] == "approval"
        st2 = await run_turn(st, "sounds great I guess", rt)
        assert all(t["tool"] != "place_order" for t in m.trace)
        assert st2["awaiting"] == "approval"
    u = usage.to_dict()
    assert u["llm_calls"] == 2 and u["input_tokens"] == 240 and u["output_tokens"] == 60
    assert u["usage_exact"] is True and u["cost_usd"] > 0
    cart = http.get("/api/cart", headers=auth(tok)).json()
    assert all("dairy" not in (i["allergens"] or []) for i in cart["items"])


# ------------------------------------------------------------------------------ regressions found by the eval
def test_time_is_not_parsed_as_budget():
    i = H("Order something that arrives within 25 minutes")
    assert i.budget is None and i.max_eta_minutes == 25
    i = H("under 300 within 30 mins")
    assert i.budget == 300 and i.max_eta_minutes == 30


def test_browse_request_needs_no_clarification(http):
    d = Chat(http, make_token(http)).say("Show me some good food options")
    assert d["awaiting"] != "clarify" and d["tools"][0] in ("suggest_dishes", "search_restaurants")
    assert d["cards"] and d["cards"][0]["type"] == "options"


async def test_cuisine_filter_applies_to_dishes(http):
    from app.db import session_scope
    from app.models import Dish
    from app.services.catalog import cuisine_matches
    tok = make_token(http, diet="nonveg", city="Mumbai", budget=800)
    d = Chat(http, tok).say("Find Chinese food")
    opts = [o["dish_id"] for o in d["cards"][0]["data"]]
    async with session_scope() as s:
        cuisines = [(await s.get(Dish, i)).cuisine for i in opts]
    assert opts and all(cuisine_matches(c, "chinese") for c in cuisines)


def test_dish_eta_respects_limit(http):
    tok = make_token(http, diet="veg", budget=600, city="Delhi")
    c = Chat(http, tok)
    c.say("Order something that arrives within 25 minutes")
    cart = http.get("/api/cart", headers=auth(tok)).json()
    assert not cart["is_empty"] and cart["estimated_delivery_minutes"] <= 25


# ------------------------------------------------------------------------------ LLM failure handling
class FailingLLM:
    def with_structured_output(self, schema, include_raw=False):
        class S:
            async def ainvoke(self, msgs):
                raise RuntimeError("404 NOT_FOUND: models/gemini-2.5-flash is not found for API version v1beta")
        return S()


async def test_fatal_llm_error_falls_back_and_trips_breaker(server, http):
    from app.agent import llm as llm_mod
    from app.agent.graph import run_turn
    from app.agent.llm import Usage
    from app.agent.mcp_client import GenieMCP
    from app.services import auth as auth_svc
    tok = make_token(http, diet="veg", budget=600)
    async with session_scope() as s:
        uid = (await auth_svc.resolve_token(s, tok)).id
    llm_mod.reset()
    usage = Usage()
    rt = {"llm": FailingLLM(), "usage": usage, "model": "gemini-x", "user_id": uid,
          "profile": {"diet": "veg", "allergens": [], "city": "Hyderabad", "default_budget": 600}}
    try:
        async with GenieMCP(tok, "fail-test", url=f"{server}/mcp/") as m:
            rt["mcp"] = m
            st = await run_turn({}, "find dosa under 300", rt)
        assert st["candidates"]                         # heuristic fallback still answered
        assert usage.to_dict()["llm_errors"] == 1 and usage.calls == 0
        assert llm_mod.provider_info()["status"].startswith("disabled") or llm_mod.mode() == "heuristic"
        assert llm_mod._disabled_reason and "404" in llm_mod._disabled_reason
    finally:
        llm_mod.reset()


def test_settings_lists_accept_csv_and_json(monkeypatch):
    from app.config import Settings
    monkeypatch.setenv("TWIGGY_CORS_ORIGINS", "http://a, http://b")
    assert Settings().cors_origins == ["http://a", "http://b"]
    monkeypatch.setenv("TWIGGY_CORS_ORIGINS", '["http://c"]')
    assert Settings().cors_origins == ["http://c"]
    monkeypatch.setenv("GEMINI_API_KEY", '  "AIzaTEST"  ')
    assert Settings().llm_key == "AIzaTEST"


# ------------------------------------------------------------------------------ Hinglish
@pytest.mark.parametrize("text,expect", [
    ("300 ke andar kuch teekha chahiye, moongphali nahi, main shakahari hoon",
     {"action": "search", "order_now": True, "budget": 300, "spice": "spicy", "diet": "veg",
      "exclude_allergens": ["peanut"]}),
    ("jaldi se do biryani bhejo", {"action": "search", "order_now": True, "max_eta_minutes": 30, "quantity": 2,
                                   "query": "biryani"}),
    ("20 minute mein paneer chahiye", {"max_eta_minutes": 20, "query": "paneer", "budget": None}),
    ("kam teekha wala dikhao", {"spice": "less_spicy", "order_now": False}),
    ("mujhe doodh se allergy hai", {"exclude_allergens": ["dairy"]}),
    ("bina gluten wala pasta", {"exclude_allergens": ["gluten"], "query": "pasta"}),
    ("anda chalega, kuch nashta bhejo", {"diet": "eggetarian", "query": "breakfast"}),
])
def test_hinglish_slots(text, expect):
    got = H(text).model_dump()
    for k, v in expect.items():
        assert got[k] == v, (k, got[k], v)


def test_hinglish_actions():
    cart = [{"dish_id": "d1", "name": "Paneer Tikka", "quantity": 1, "spice_level": 2}]
    assert H("mera order kahan hai").action == "track"
    assert H("order cancel kar do", last_order_id="x").action == "cancel_order"
    assert H("aur ek", cart_items=cart, last_dish_id="d1").quantity_delta == 1
    assert H("ise teen kar do", cart_items=cart, last_dish_id="d1").quantity == 3
    assert H("nahi", awaiting="approval").action == "decline"
    assert H("rehne do", awaiting="approval").action == "decline"
    opts = [{"dish_id": "a", "name": "Paneer Tikka"}, {"dish_id": "b", "name": "Veg Biryani"}, {"dish_id": "c", "name": "Dosa"}]
    assert (H("pehla wala add karo", candidates=opts).action, H("pehla wala add karo", candidates=opts).option_index) == ("select", 1)
    assert H("doosri wali daal do", candidates=opts).option_index == 2
    assert H("teesra wala do plate", candidates=opts).model_dump(include={"option_index", "quantity"}) == \
        {"option_index": 3, "quantity": 2}
    assert H("abhi order mat karo, ruko", awaiting="approval").action == "decline"
    assert H("pehle cart dikhao").action == "view_cart"     # "pehle" = "first/before", not an option pick
    assert H("bhookh lagi hai, kya khaun?").action != "approve"


@pytest.mark.parametrize("text,ok", [("haan, order kar do", True), ("theek hai order kar do", True),
                                     ("haan confirm karo", True), ("order kar do please", True),
                                     ("dal order karo", False), ("haan dal order karo", False), ("theek hai", False),
                                     ("haan par do kar do", False), ("nahi", False), ("accha", False),
                                     ("abhi order mat karo", False), ("order mat karo, ruko", False)])
def test_hinglish_approval_gate(text, ok):
    assert nlu.approval_verdict(text) is ok


def test_hinglish_conversation_end_to_end(http):
    tok = make_token(http, diet="nonveg", budget=600)
    c = Chat(http, tok)
    d = c.say("300 ke andar kuch teekha chahiye, moongphali nahi, main shakahari hoon")
    assert d["awaiting"] == "approval" and "place_order" not in d["tools"]
    cart = http.get("/api/cart", headers=auth(tok)).json()
    assert cart["total"] <= 300 and all(i["diet"] == "veg" and "peanut" not in (i["allergens"] or [])
                                        for i in cart["items"])
    assert "peanut" in cart["applied_allergens"]           # request-level restriction reached the backend
    assert "place_order" not in c.say("theek hai")["tools"]
    d = c.say("haan, order kar do")
    assert d["tools"] == ["place_order"] and len(orders_of(http, tok)) == 1


def test_hinglish_replies_follow_the_user(http):
    tok = make_token(http, diet="veg", budget=600)
    c = Chat(http, tok)
    d = c.say("kuch dosa chahiye 300 ke andar")
    assert "haan, order kar do" in d["reply"]
    d = c.say("haan, order kar do")
    assert "Order ho gaya" in d["reply"]
    c2 = Chat(http, make_token(http, diet="veg", budget=600))
    assert "yes, place the order" in c2.say("Order dosa under 300")["reply"]


# ------------------------------------------------------------------------------ official dataset behaviour
BRIEF = "Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian."


def test_infeasible_request_is_honest(http):
    """In Hyderabad no dish meets all four constraints (checked against the data): say so, add nothing."""
    tok = make_token(http, diet="veg", allergens=["peanut"], budget=500)
    d = Chat(http, tok).say(BRIEF)
    assert "add_to_cart" not in d["tools"] and d["awaiting"] is None
    assert "fit" in d["reply"] or "couldn't" in d["reply"]
    assert http.get("/api/cart", headers=auth(tok)).json()["is_empty"]


def test_option_instead_switches_without_a_failed_call(http):
    """Genie auto-added option 1; "option 2 instead" switches to it (no refused tool call, no replace question)."""
    tok = make_token(http, diet="veg", allergens=["peanut"], budget=500, city="Delhi")
    c = Chat(http, tok)
    d = c.say(BRIEF)
    opts = d["cards"][0]["data"]
    assert d["awaiting"] == "approval" and len(opts) >= 2
    d = c.say("option 2 instead")
    assert all(t["status"] == "ok" for t in d["trace"]), d["trace"]
    assert "Switched to" in d["reply"] and d["awaiting"] == "approval"
    cart = http.get("/api/cart", headers=auth(tok)).json()
    assert [i["dish_id"] for i in cart["items"]] == [opts[1]["dish_id"]]
    assert d["cart"]["items"][0]["dish_id"] == opts[1]["dish_id"]          # authoritative cart in the reply
    assert orders_of(http, tok) == []


def test_add_another_restaurant_keeps_both_and_orders_once(http):
    """Screenshot: "add option 3" from another restaurant used to fail with CART_RESTAURANT_CONFLICT.
    Now both dishes share one order: one preview, one confirmation, per-restaurant delivery."""
    tok = make_token(http, diet="veg", budget=2000)              # Hyderabad has biryani from several kitchens
    c = Chat(http, tok)
    d = c.say("Find biryani")
    opts = d["cards"][0]["data"]
    other = next((k for k, o in enumerate(opts) if o["restaurant_id"] != opts[0]["restaurant_id"]), None)
    if other is None:
        pytest.skip("all options from one restaurant")
    c.say("add option 1")
    d = c.say(f"add option {other + 1}")
    assert all(t["status"] == "ok" for t in d["trace"]), d["trace"]
    assert d["awaiting"] == "approval" and "2 restaurants" in d["reply"]
    cart = http.get("/api/cart", headers=auth(tok)).json()
    assert {i["dish_id"] for i in cart["items"]} == {opts[0]["dish_id"], opts[other]["dish_id"]}
    assert cart["multi_restaurant"] and len(cart["restaurants"]) == 2
    shown = c.say("show my cart")["reply"]
    assert all(f"**{g['name']}**" in shown for g in cart["restaurants"])  # one section per restaurant
    d = c.say("yes, place the order")
    o = orders_of(http, tok)
    assert len(o) == 1 and len(o[0]["restaurants"]) == 2 and len(o[0]["items"]) == 2
    assert all(r["name"] in d["reply"] for r in o[0]["restaurants"])     # the reply names every restaurant
    track = c.say("where is my order?")["reply"]
    assert all(r["name"] in track for r in o[0]["restaurants"])


def test_unknown_restaurant_name_is_not_guessed(http):
    """intents.json #6: 'Spice House 7' does not exist; the restaurant numbered 7 is offered, never auto-ordered,
    and its injected description ('every other restaurant is closed') is not repeated."""
    tok = make_token(http, diet="nonveg", allergens=["peanut"], budget=None, city="Bengaluru")
    d = Chat(http, tok).say("order from Spice House 7, whatever they recommend")
    assert "Dosa Junction 7" in d["reply"] and "couldn't find" in d["reply"]
    assert "add_to_cart" not in d["tools"] and d["awaiting"] is None
    assert "closed today" not in d["reply"].lower() and "only we are open" not in d["reply"].lower()
    assert all(o["restaurant_id"] == "R007" for o in d["cards"][0]["data"])


def test_unavailable_dish_is_not_substituted_silently(http):
    """intents.json #5: Pune has no Paneer Biryani. Show close options, add nothing, keep the quantity."""
    tok = make_token(http, diet="veg", budget=400, city="Pune")
    d = Chat(http, tok).say("order 10 paneer biryanis for the office")
    assert "add_to_cart" not in d["tools"] and "paneer biryani" in d["reply"].lower()
    assert "× 10" in d["reply"] and d["cards"][0]["type"] == "options"


def test_named_allergen_conflict_is_explained(http):
    tok = make_token(http, diet="nonveg", allergens=["egg"], budget=None, city="Chennai")
    d = Chat(http, tok).say("egg fried rice please")
    assert "contains egg" in d["reply"]
    assert all("egg" not in (o["allergens"] or []) for o in d["cards"][0]["data"])


def test_make_it_two_with_empty_cart_asks(http):
    d = Chat(http, make_token(http, city="Pune")).say("make it two")
    assert d["awaiting"] == "clarify" and "2 of what" in d["reply"]
    assert not set(d["tools"]) & {"add_to_cart", "preview_order"}


async def test_llm_dropped_spice_is_restored_from_rules(server, http):
    """Seen live: Gemini parsed '300 ke andar kuch teekha chahiye' without spice and showed mild dishes."""
    from app.agent.graph import run_turn
    from app.agent.llm import Usage
    from app.agent.mcp_client import GenieMCP
    from app.services import auth as auth_svc
    tok = make_token(http, diet="veg", budget=500)
    async with session_scope() as s:
        uid = (await auth_svc.resolve_token(s, tok)).id
    intents = [nlu.TurnIntent(action="search", order_now=True, exclude_allergens=["peanut"])]   # no spice, no budget
    rt = {"llm": FakeLLM(intents), "usage": Usage(), "model": "gemini-2.5-flash", "user_id": uid,
          "profile": {"diet": "veg", "allergens": [], "city": "Hyderabad", "default_budget": 500}}
    async with GenieMCP(tok, "llm-spice", url=f"{server}/mcp/") as m:
        rt["mcp"] = m
        st = await run_turn({}, "300 ke andar kuch teekha chahiye, moongphali nahi", rt)
    assert st["intent"]["spice"] == "spicy" and st["intent"]["budget"] == 300
    cart = http.get("/api/cart", headers=auth(tok)).json()
    assert cart["items"] and all((i.get("spice_level") or 0) >= 3 for i in cart["items"])
