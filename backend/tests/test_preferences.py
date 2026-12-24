"""G2 preference memory: "my usual", "same as last time", "what do I usually order?".

Reordering must go through the same guardrails and confirmation as any order: a remembered dish is re-checked
against the user's *current* profile, and nothing is placed without the user's own "yes"."""
from tests.conftest import auth, make_token
from tests.test_agent import Chat, orders_of
from tests.test_mcp import call, mcp_client

FIRST = "Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian."


def _place_first_order(http, tok) -> dict:
    c = Chat(http, tok)
    d = c.say(FIRST)
    assert d["awaiting"] == "approval", d["reply"]
    c.say("yes, place the order")
    orders = orders_of(http, tok)
    assert len(orders) == 1
    return orders[0]


def test_no_history_means_no_usual(http):
    tok = make_token(http, diet="veg", city="Delhi")
    d = Chat(http, tok).say("order my usual")
    assert "haven't ordered" in d["reply"]
    assert d["tools"] == ["get_preferences"] and not orders_of(http, tok)


def test_my_usual_reorders_through_preview_and_waits_for_yes(http):
    tok = make_token(http, diet="veg", allergens=["peanut"], budget=500, city="Delhi")
    first = _place_first_order(http, tok)
    dish = first["items"][0]

    c = Chat(http, tok)                          # a new conversation: memory comes from past orders, not the chat
    d = c.say("order my usual")
    assert d["tools"][0] == "get_preferences"
    assert "add_to_cart" in d["tools"] and d["tools"][-1] == "preview_order"
    assert "place_order" not in d["tools"]
    assert d["awaiting"] == "approval"
    assert dish["name"] in d["reply"] and "usual" in d["reply"].lower()
    cart = http.get("/api/cart", headers=auth(tok)).json()
    assert [(i["dish_id"], i["quantity"]) for i in cart["items"]] == [(dish["dish_id"], dish["quantity"])]
    assert len(orders_of(http, tok)) == 1        # still only the first order

    c.say("yes, place the order")
    orders = orders_of(http, tok)
    assert len(orders) == 2 and orders[0]["items"][0]["dish_id"] == dish["dish_id"]


def test_same_as_last_time_and_hinglish(http):
    tok = make_token(http, diet="veg", allergens=["peanut"], budget=500, city="Delhi")
    first = _place_first_order(http, tok)
    d = Chat(http, tok).say("wahi jo pichli baar mangaya tha, phir se order kar do")
    assert d["awaiting"] == "approval" and d["tools"][-1] == "preview_order"
    cart = http.get("/api/cart", headers=auth(tok)).json()
    assert {i["dish_id"] for i in cart["items"]} == {i["dish_id"] for i in first["items"]}


def test_what_do_i_usually_order_only_tells(http):
    tok = make_token(http, diet="veg", allergens=["peanut"], budget=500, city="Delhi")
    first = _place_first_order(http, tok)
    d = Chat(http, tok).say("what do I usually order?")
    assert first["items"][0]["name"] in d["reply"]
    assert d["tools"] == ["get_preferences"] and d["awaiting"] is None
    assert http.get("/api/cart", headers=auth(tok)).json()["items"] == []


def test_usual_is_rechecked_against_the_current_profile(http):
    tok = make_token(http, diet="veg", allergens=["peanut"], budget=500, city="Delhi")
    _place_first_order(http, tok)
    # the menu data can't confirm any dish is sesame-free, so nothing may be offered any more
    assert http.put("/api/profile", json={"allergens": ["peanut", "sesame"]}, headers=auth(tok)).status_code == 200
    d = Chat(http, tok).say("order my usual")
    assert "add_to_cart" not in d["tools"] and d["awaiting"] is None
    assert "can't be ordered now" in d["reply"]
    assert http.get("/api/cart", headers=auth(tok)).json()["items"] == []


async def test_get_preferences_mcp_tool_is_per_user(server, http):
    a = make_token(http, diet="veg", allergens=["peanut"], budget=500, city="Delhi")
    first = _place_first_order(http, a)
    b = make_token(http, diet="veg", allergens=["peanut"], budget=500, city="Delhi")
    async with mcp_client(server, a) as c:
        tools = {t.name for t in (await c.list_tools()).tools}
        assert "get_preferences" in tools
        r = await call(c, "get_preferences", {})
        assert r["ok"] and r["result"]["order_count"] == 1
        fav = r["result"]["favourites"][0]
        assert fav["dish_id"] == first["items"][0]["dish_id"] and fav["eligible"] and fav["times_ordered"] == 1
        assert r["result"]["last_order"]["order_id"] == first["order_id"]
    async with mcp_client(server, b) as c:          # another user sees nothing of A's history
        r = await call(c, "get_preferences", {})
        assert r["ok"] and r["result"]["order_count"] == 0 and r["result"]["favourites"] == []


async def test_cancelled_orders_are_not_remembered(server, http):
    tok = make_token(http, diet="veg", allergens=["peanut"], budget=500, city="Delhi")
    first = _place_first_order(http, tok)
    r = http.post(f"/api/orders/{first['order_id']}/cancel", json={"reason": "changed my mind"}, headers=auth(tok))
    assert r.status_code == 200, r.text
    async with mcp_client(server, tok) as c:
        r = await call(c, "get_preferences", {})
        assert r["result"]["order_count"] == 0
