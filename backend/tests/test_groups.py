"""Group orders: shared link, per-person safety, host checkout into the normal confirmation flow."""
from datetime import timedelta

import pytest
from sqlalchemy import update

from app import clock
from app.db import session_scope
from app.models import GroupOrder
from tests.conftest import auth, make_token
from tests.test_agent import Chat, orders_of
from tests.test_mcp import call, mcp_client


def pick_restaurant(http, tok):
    """An open Hyderabad restaurant whose menu has a veg dish without peanuts/dairy and a non-veg dish."""
    rs = http.get("/api/restaurants", params={"limit": 20}, headers=auth(tok)).json()["restaurants"]
    for r in rs:
        m = http.get(f"/api/restaurants/{r['restaurant_id']}/menu", headers=auth(tok)).json()["dishes"]
        veg = [d for d in m if d["diet"] == "veg" and d["allergens"] is not None
               and not {"peanut", "dairy"} & set(d["allergens"]) and d["price"] <= 400]
        nonveg = [d for d in m if d["diet"] == "nonveg" and d["price"] <= 600]
        unsafe = [d for d in m if d["diet"] == "veg" and d["allergens"] and "dairy" in d["allergens"]]
        if veg and nonveg and unsafe:
            return r["restaurant_id"], veg[0], nonveg[0], unsafe[0]
    pytest.skip("no suitable restaurant open")


@pytest.fixture
def host(http):
    return make_token(http, diet="veg", allergens=[], budget=300)    # small budget: group checkout must not trip it


def add(http, code, name, diet, dish, allergens=(), qty=1, tok=None):
    return http.post(f"/api/groups/{code}/items", json={"name": name, "diet": diet, "allergens": list(allergens),
                                                        "dish_id": dish["dish_id"], "quantity": qty},
                     headers=auth(tok) if tok else {})


def test_group_order_end_to_end_with_per_person_safety(http, host):
    rid, veg, nonveg, dairy_dish = pick_restaurant(http, make_token(http, diet="nonveg", budget=5000))
    g = http.post("/api/groups", json={"restaurant_id": rid}, headers=auth(host)).json()
    code = g["code"]
    assert len(code) >= 16 and g["share_url"].endswith(f"/group/{code}") and g["is_host"] and g["status"] == "OPEN"

    # public menu reflects the friend's declared restrictions
    m = http.get(f"/api/groups/{code}/menu", params={"diet": "veg", "allergens": "dairy"}).json()
    assert all((d["diet"] == "veg" and "dairy" not in (d["allergens"] or [])) for d in m["dishes"] if d["eligible"])

    # friend A (non-veg) can add chicken even though the host is vegetarian
    r = add(http, code, "Ravi", "nonveg", nonveg, qty=2)
    assert r.status_code == 201
    ravi_token, ravi_item = r.json()["edit_token"], r.json()["item_id"]
    # friend B (veg, dairy allergy) is protected by THEIR rules
    assert add(http, code, "Meera", "veg", nonveg).json()["error"]["code"] == "DIET_MISMATCH"
    assert add(http, code, "Meera", "veg", dairy_dish, allergens=["milk"]).json()["error"]["code"] == "ALLERGEN_PRESENT"
    assert add(http, code, "Meera", "veg", veg, allergens=["dairy"]).status_code == 201
    # host adds for themselves
    assert add(http, code, "Host", "veg", veg, tok=host).status_code == 201

    # only the adder (or host) can remove an item
    assert http.delete(f"/api/groups/{code}/items/{ravi_item}").status_code == 401
    assert http.delete(f"/api/groups/{code}/items/{ravi_item}", headers={"X-Group-Token": "forged"}).status_code == 401
    view = http.get(f"/api/groups/{code}", headers={"X-Group-Tokens": ravi_token}).json()
    assert [i["mine"] for i in view["items"]] == [True, False, False]
    assert view["item_count"] == 4 and {p["name"] for p in view["participants"]} == {"Ravi", "Meera", "Host"}

    # non-host can't check out; host can
    other = make_token(http)
    assert http.post(f"/api/groups/{code}/checkout", headers=auth(other)).status_code == 404
    cart = http.post(f"/api/groups/{code}/checkout", headers=auth(host)).json()
    assert cart["group_id"] and not cart["warnings"]
    lines = {i["dish_id"]: i for i in cart["items"]}
    assert lines[nonveg["dish_id"]]["for_names"] == "Ravi" and lines[nonveg["dish_id"]]["quantity"] == 2
    assert lines[veg["dish_id"]]["for_names"] == "Meera, Host" and lines[veg["dish_id"]]["quantity"] == 2

    # link is locked now
    assert add(http, code, "Late", "nonveg", nonveg).json()["error"]["code"] == "GROUP_CLOSED"
    assert http.post(f"/api/groups/{code}/checkout", headers=auth(host)).json()["error"]["code"] == "GROUP_ALREADY_CHECKED_OUT"

    # normal secure flow: preview -> place; the veg host's profile doesn't block Ravi's chicken, budget not applied
    p = http.post("/api/orders/preview", headers=auth(host)).json()
    assert p["total"] > 300
    o = http.post("/api/orders", json={"confirmation_id": p["confirmation_id"]}, headers=auth(host)).json()
    assert o["status"] == "PLACED"
    assert {i.get("for") for i in o["items"]} == {"Ravi", "Meera, Host"}
    assert http.get("/api/cart", headers=auth(host)).json()["group_id"] is None


def test_signed_in_friend_profile_is_enforced(http, host):
    rid, veg, nonveg, dairy_dish = pick_restaurant(http, make_token(http, diet="nonveg", budget=5000))
    code = http.post("/api/groups", json={"restaurant_id": rid}, headers=auth(host)).json()["code"]
    friend = make_token(http, diet="veg", allergens=["dairy"])
    # declares nonveg with no allergies, but their saved profile is stricter
    assert add(http, code, "Asha", "nonveg", nonveg, tok=friend).json()["error"]["code"] == "DIET_MISMATCH"
    assert add(http, code, "Asha", "nonveg", dairy_dish, tok=friend).json()["error"]["code"] == "ALLERGEN_PRESENT"


async def test_expired_cancelled_and_invalid_links(http, host):
    rid, veg, *_ = pick_restaurant(http, make_token(http, diet="nonveg", budget=5000))
    code = http.post("/api/groups", json={"restaurant_id": rid}, headers=auth(host)).json()["code"]
    assert http.get("/api/groups/not-a-real-code-123").status_code == 404
    async with session_scope() as s:
        await s.execute(update(GroupOrder).where(GroupOrder.code == code)
                        .values(expires_at=clock.now() - timedelta(hours=10)))
    assert add(http, code, "X", "veg", veg).json()["error"]["code"] == "GROUP_CLOSED"
    code2 = http.post("/api/groups", json={"restaurant_id": rid}, headers=auth(host)).json()["code"]
    assert http.post(f"/api/groups/{code2}/cancel", headers=auth(make_token(http))).status_code == 404
    assert http.post(f"/api/groups/{code2}/cancel", headers=auth(host)).json()["status"] == "CANCELLED"
    assert add(http, code2, "X", "veg", veg).json()["error"]["code"] == "GROUP_CLOSED"
    assert http.post(f"/api/groups/{code2}/checkout", headers=auth(host)).json()["error"]["code"] == "GROUP_CLOSED"
    # validation
    r = http.post(f"/api/groups/{code2}/items", json={"name": "", "diet": "veg", "dish_id": "x"})
    assert r.status_code == 422


async def test_group_mcp_tools(server, http, host):
    rid, veg, nonveg, _ = pick_restaurant(http, make_token(http, diet="nonveg", budget=5000))
    async with mcp_client(server, host) as c:
        g = await call(c, "create_group_order", {"restaurant_id": rid})
        assert g["ok"] and g["result"]["share_url"]
        code = g["result"]["code"]
        add(http, code, "Ravi", "nonveg", nonveg)
        st = await call(c, "group_order_status", {"code": code})
        assert st["result"]["item_count"] == 1
        cart = await call(c, "checkout_group_order", {"code": code})
        assert cart["ok"] and cart["result"]["items"][0]["for_names"] == "Ravi"
        p = await call(c, "preview_order")
        assert (await call(c, "place_order", {"confirmation_id": p["result"]["confirmation_id"]}))["ok"]


def test_genie_group_flow_needs_explicit_approval(http, host):
    c = Chat(http, host)
    d = c.say("start a group order")
    assert "Which restaurant" in d["reply"] and d["tools"] == []
    d = c.say("find dal")
    rid = d["cards"][0]["data"][0]["restaurant_id"]
    d = c.say("start a group order")
    assert d["tools"] == ["create_group_order"] and d["cards"][0]["type"] == "group"
    code = d["cards"][0]["data"]["code"]
    menu = http.get(f"/api/groups/{code}/menu", params={"diet": "nonveg"}).json()["dishes"]
    dish = next(x for x in menu if x["eligible"] and x["price"] <= 500)
    assert add(http, code, "Ravi", "nonveg", dish).status_code == 201
    assert "Ravi" in c.say("who added what?")["reply"]
    d = c.say("check out the group order")
    assert d["tools"] == ["checkout_group_order", "preview_order"] and d["awaiting"] == "approval"
    assert orders_of(http, host) == []
    d = c.say("Yes, place the order")
    assert d["tools"] == ["place_order"] and len(orders_of(http, host)) == 1
    assert rid


def test_names_cannot_contain_commas(http, host):
    """An order line's "for" text joins owners with commas, so a name with a comma would be ambiguous."""
    rid, veg, _, _ = pick_restaurant(http, host)
    code = http.post("/api/groups", json={"restaurant_id": rid}, headers=auth(host)).json()["code"]
    r = add(http, code, "Ravi, Meera", "veg", veg)
    assert r.status_code == 201
    assert r.json()["group"]["items"][0]["participant_name"] == "Ravi Meera"
