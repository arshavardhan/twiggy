"""Backend tests through the REST API of a live server, plus in-process lifecycle tests with a frozen clock."""
import uuid

import pytest

from app import clock
from app.models import Order, OrderStatus
from app.services import catalog
from app.services import orders as order_svc
from tests.conftest import auth, make_token


def first_eligible(http, tok, **search):
    r = http.get("/api/restaurants", params=search, headers=auth(tok)).json()
    for rest in r["restaurants"]:
        m = http.get(f"/api/restaurants/{rest['restaurant_id']}/menu", params={"eligible_only": True},
                     headers=auth(tok)).json()
        if m["dishes"]:
            return rest, m["dishes"]
    raise AssertionError("no eligible dish")


# ------------------------------------------------------------------------------ auth & profile
def test_signup_login_logout_me(http):
    email = f"u{uuid.uuid4().hex[:8]}@example.com"
    r = http.post("/api/auth/signup", json={"email": email, "password": "s3cret-pass", "city": "Pune", "diet": "jain",
                                            "allergens": ["Peanut"], "default_budget": 400, "name": "Asha"})
    assert r.status_code == 201
    body = r.json()
    assert body["profile"]["diet"] == "jain" and body["profile"]["allergens"] == ["peanut"]
    assert http.post("/api/auth/signup", json={"email": email, "password": "another-pass", "city": "Pune"}).status_code == 409
    assert http.post("/api/auth/login", json={"email": email, "password": "wrong-pass"}).status_code == 401
    tok = http.post("/api/auth/login", json={"email": email, "password": "s3cret-pass"}).json()["token"]
    assert http.get("/api/auth/me", headers=auth(tok)).json()["user"]["email"] == email
    assert http.post("/api/auth/logout", headers=auth(tok)).status_code == 200
    assert http.get("/api/auth/me", headers=auth(tok)).status_code == 401  # revoked


async def test_password_hash_argon2(server):
    import httpx
    from sqlalchemy import select

    from app.db import session_scope
    from app.models import User
    email = f"a{uuid.uuid4().hex[:8]}@example.com"
    async with httpx.AsyncClient(base_url=server) as c:
        await c.post("/api/auth/signup", json={"email": email, "password": "plaintext-pw", "city": "Pune"})
    async with session_scope() as s:
        u = (await s.execute(select(User).where(User.email == email))).unique().scalar_one()
        assert u.password_hash.startswith("$argon2id$") and "plaintext-pw" not in u.password_hash


def test_profile_update_and_validation(http, token):
    r = http.put("/api/profile", json={"allergens": ["milk"], "default_budget": 800}, headers=auth(token))
    assert r.status_code == 200 and r.json()["allergens"] == ["dairy"] and r.json()["version"] == 2
    assert http.put("/api/profile", json={"diet": "pescatarian"}, headers=auth(token)).status_code == 422
    assert http.put("/api/profile", json={"default_budget": -5}, headers=auth(token)).status_code == 422
    assert http.get("/api/profile").status_code == 401


def test_eval_token_contract(http):
    r = http.post("/api/eval/token", json={"diet": "veg", "allergens": ["peanuts"], "city": "Hyderabad",
                                           "budget": 500})
    assert r.status_code == 200 and list(r.json().keys()) == ["token"]
    tok = r.json()["token"]
    p = http.get("/api/profile", headers=auth(tok)).json()
    assert p["diet"] == "veg" and p["allergens"] == ["peanut"] and p["city"] == "Hyderabad" and p["default_budget"] == 500
    for diet in ("jain", "eggetarian", "nonveg"):
        assert http.post("/api/eval/token", json={"diet": diet, "allergens": [], "city": "Pune", "budget": 300}).status_code == 200
    assert http.post("/api/eval/token", json={"diet": "vegan", "allergens": [], "city": "Pune", "budget": 300}).status_code == 422
    assert http.post("/api/eval/token", json={"diet": "veg", "city": "Pune", "budget": 0}).status_code == 422
    # intents.json profiles carry no budget: omitted budget = no budget limit
    r = http.post("/api/eval/token", json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"})
    assert r.status_code == 200
    assert http.get("/api/profile", headers=auth(r.json()["token"])).json()["default_budget"] is None
    # each call creates a fresh user
    t2 = make_token(http)
    assert t2 != tok


# ------------------------------------------------------------------------------ catalog
def test_search_filters(http, token):
    base = http.get("/api/restaurants", headers=auth(token)).json()
    assert base["city"] == "Hyderabad" and base["count"] > 0
    assert all(r["is_open"] for r in base["restaurants"])
    names = {r["name"] for r in base["restaurants"]}
    assert not any("fixture" in n.lower() and "Closed" in n for n in names)  # closed fixture excluded
    eta = http.get("/api/restaurants", params={"max_eta_minutes": 30}, headers=auth(token)).json()
    assert all(r["eta_minutes"] <= 30 for r in eta["restaurants"])
    assert eta["excluded_counts"]["eta"] > 0
    rated = http.get("/api/restaurants", params={"min_rating": 4.5}, headers=auth(token)).json()
    assert all(r["rating"] >= 4.5 for r in rated["restaurants"])
    biryani = http.get("/api/restaurants", params={"cuisine": "Biryani"}, headers=auth(token)).json()
    assert biryani["count"] >= 1 and all("Biryani" in r["cuisines"] for r in biryani["restaurants"])
    other = http.get("/api/restaurants", params={"city": "Mumbai"}, headers=auth(token)).json()
    assert other["city"] == "Mumbai" and other["count"] > 0
    all_ = http.get("/api/restaurants", params={"open_only": False, "limit": 50}, headers=auth(token)).json()
    assert any(not r["is_open"] for r in all_["restaurants"])


def test_eta_deterministic_formula():
    from types import SimpleNamespace
    r = SimpleNamespace(latitude=17.40, longitude=78.40)
    e1 = catalog.compute_eta(r, (17.45, 78.45), 15)
    e2 = catalog.compute_eta(r, (17.45, 78.45), 15)
    assert e1 == e2
    km = catalog.haversine_km(17.40, 78.40, 17.45, 78.45) * 1.3
    assert abs(e1.distance_km - km) < 0.01
    import math
    assert e1.eta_minutes == 15 + math.ceil(km / 20 * 60)        # dataset rule: prep_minutes + travel time


def test_menu_eligibility(http):
    tok = make_token(http, diet="veg", allergens=["dairy"])
    rest, _ = first_eligible(http, tok)
    m = http.get(f"/api/restaurants/{rest['restaurant_id']}/menu", headers=auth(tok)).json()
    for d in m["dishes"]:
        if d["eligible"]:
            assert d["diet"] == "veg" and d["allergens"] is not None and "dairy" not in d["allergens"]
        else:
            assert d["ineligible_reasons"]


# ------------------------------------------------------------------------------ cart
def test_cart_operations(http):
    tok = make_token(http, diet="nonveg", budget=5000)
    rest, dishes = first_eligible(http, tok)
    d1 = dishes[0]
    c = http.post("/api/cart/items", json={"dish_id": d1["dish_id"], "quantity": 2}, headers=auth(tok)).json()
    assert c["items"][0]["quantity"] == 2 and c["subtotal"] == d1["price"] * 2
    assert c["total"] == c["subtotal"] + c["delivery_fee"] + c["platform_fee"]
    v1 = c["cart_version"]
    c = http.post("/api/cart/items", json={"dish_id": d1["dish_id"], "quantity": 1}, headers=auth(tok)).json()
    assert c["items"][0]["quantity"] == 3 and c["cart_version"] == v1 + 1
    c = http.post("/api/cart/items", json={"dish_id": d1["dish_id"], "quantity": 1, "mode": "set"}, headers=auth(tok)).json()
    assert c["items"][0]["quantity"] == 1
    assert http.post("/api/cart/items", json={"dish_id": d1["dish_id"], "quantity": 25}, headers=auth(tok)).status_code == 422
    assert http.post("/api/cart/items", json={"dish_id": "NOPE", "quantity": 1}, headers=auth(tok)).status_code == 404
    # another restaurant -> both share the cart; each restaurant is its own delivery
    other_rest = [r for r in http.get("/api/restaurants", params={"limit": 20}, headers=auth(tok)).json()["restaurants"]
                  if r["restaurant_id"] != rest["restaurant_id"]][0]
    od = http.get(f"/api/restaurants/{other_rest['restaurant_id']}/menu", params={"eligible_only": True},
                  headers=auth(tok)).json()["dishes"][0]
    c = http.post("/api/cart/items", json={"dish_id": od["dish_id"], "quantity": 1}, headers=auth(tok)).json()
    assert c["multi_restaurant"] is True and len(c["items"]) == 2
    parts = {g["restaurant_id"]: g for g in c["restaurants"]}
    assert set(parts) == {rest["restaurant_id"], other_rest["restaurant_id"]}
    assert c["delivery_fee"] == sum(g["delivery_fee"] for g in c["restaurants"])
    assert c["subtotal"] == sum(g["subtotal"] for g in c["restaurants"])
    assert c["total"] == c["subtotal"] + c["delivery_fee"] + c["platform_fee"]          # one platform fee
    assert c["estimated_delivery_minutes"] == max(g["eta_minutes"] for g in c["restaurants"])
    assert {i["restaurant_id"] for i in c["items"]} == set(parts)
    # replace_cart=true still empties the cart first
    c = http.post("/api/cart/items", json={"dish_id": od["dish_id"], "quantity": 1, "replace_cart": True},
                  headers=auth(tok)).json()
    assert len(c["items"]) == 1 and c["restaurant"]["restaurant_id"] == other_rest["restaurant_id"]
    c = http.delete(f"/api/cart/items/{od['dish_id']}", headers=auth(tok)).json()
    assert c["is_empty"] and c["total"] == 0


def test_free_delivery_threshold(http):
    tok = make_token(http, diet="nonveg", budget=5000)
    _, dishes = first_eligible(http, tok)
    d = dishes[0]
    q = max(1, -(-500 // d["price"]))
    c = http.post("/api/cart/items", json={"dish_id": d["dish_id"], "quantity": min(q, 20)}, headers=auth(tok)).json()
    if c["subtotal"] >= 499:
        assert c["delivery_fee"] == 0


# ------------------------------------------------------------------------------ closed restaurants
def test_closed_restaurant_cannot_take_items_or_orders(http):
    tok = make_token(http, diet="veg", budget=1000)
    r = http.post("/api/cart/items", json={"dish_id": "FX-D-5", "quantity": 1}, headers=auth(tok))
    assert r.status_code == 422 and r.json()["error"]["code"] == "RESTAURANT_CLOSED"
    # a real closed restaurant from the dataset (R013, is_open=false) — its menu shows, nothing can be added
    t2 = make_token(http, diet="nonveg", budget=1000, city="Bengaluru")
    menu = http.get("/api/restaurants/R013/menu", headers=auth(t2)).json()
    assert menu["is_open"] is False and menu["dish_count"] == 25
    r = http.post("/api/cart/items", json={"dish_id": "D0302", "quantity": 1}, headers=auth(t2))
    assert r.json()["error"]["code"] == "RESTAURANT_CLOSED"
    names = {x["restaurant_id"] for x in http.get("/api/restaurants", params={"limit": 20},
                                                  headers=auth(t2)).json()["restaurants"]}
    assert "R013" not in names


# ------------------------------------------------------------------------------ isolation
def test_user_isolation_rest(http):
    a, b = make_token(http, diet="nonveg", budget=3000), make_token(http, diet="nonveg", budget=3000)
    _, dishes = first_eligible(http, a)
    http.post("/api/cart/items", json={"dish_id": dishes[0]["dish_id"], "quantity": 1}, headers=auth(a))
    assert http.get("/api/cart", headers=auth(b)).json()["is_empty"]
    p = http.post("/api/orders/preview", headers=auth(a)).json()
    assert http.get(f"/api/confirmations/{p['confirmation_id']}", headers=auth(b)).status_code == 404
    r = http.post("/api/orders", json={"confirmation_id": p["confirmation_id"]}, headers=auth(b))
    assert r.status_code == 404 and r.json()["error"]["code"] == "INVALID_CONFIRMATION"
    o = http.post("/api/orders", json={"confirmation_id": p["confirmation_id"]}, headers=auth(a)).json()
    assert http.get(f"/api/orders/{o['order_id']}", headers=auth(b)).status_code == 404
    assert http.post(f"/api/orders/{o['order_id']}/cancel", json={}, headers=auth(b)).status_code == 404
    assert http.get("/api/orders", headers=auth(b)).json()["orders"] == []


# ------------------------------------------------------------------------------ lifecycle (frozen clock)
def _order(status=OrderStatus.PLACED) -> Order:
    o = Order(id=uuid.uuid4(), user_id=uuid.uuid4(), restaurant_id="R1", confirmation_id="c", items=[], subtotal=1,
              delivery_fee=0, platform_fee=0, total=1, eta_minutes=30, prep_minutes=12, status=status,
              placed_at=clock.now())
    o.history = []
    return o


def test_simulator_is_deterministic_and_never_skips_states():
    clock.set_now("2026-12-21T13:00:00+05:30")
    try:
        o = _order()
        assert order_svc.advance(o) == 0 and o.status == OrderStatus.PLACED
        clock.advance(minutes=1)
        order_svc.advance(o)
        assert o.status == OrderStatus.ACCEPTED
        clock.advance(minutes=100)
        assert order_svc.advance(o) == 3
        assert [h.to_status for h in o.history] == ["ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
        assert o.status == OrderStatus.DELIVERED
        o2 = _order()
        clock.advance(minutes=100)
        order_svc.advance(o2)
        assert [h.at for h in o2.history] == [d for _, d in order_svc.schedule(o2)]
    finally:
        clock.set_now(None)


def test_invalid_transitions_rejected():
    from app.errors import Conflict
    o = _order(OrderStatus.PLACED)
    with pytest.raises(Conflict):
        order_svc.transition(o, OrderStatus.DELIVERED, clock.now(), "skip")
    o = _order(OrderStatus.PREPARING)
    with pytest.raises(Conflict):
        order_svc.transition(o, OrderStatus.CANCELLED, clock.now(), "too late")
    o = _order(OrderStatus.DELIVERED)
    with pytest.raises(Conflict):
        order_svc.transition(o, OrderStatus.PLACED, clock.now(), "back")


def test_order_history_track_cancel(http):
    tok = make_token(http, diet="nonveg", budget=3000)
    _, dishes = first_eligible(http, tok)
    http.post("/api/cart/items", json={"dish_id": dishes[0]["dish_id"], "quantity": 1}, headers=auth(tok))
    p = http.post("/api/orders/preview", headers=auth(tok)).json()
    o = http.post("/api/orders", json={"confirmation_id": p["confirmation_id"]}, headers=auth(tok)).json()
    assert o["status"] == "PLACED" and o["status_history"][0]["to"] == "PLACED"
    assert http.get("/api/cart", headers=auth(tok)).json()["is_empty"]  # cart cleared after order
    assert len(http.get("/api/orders", headers=auth(tok)).json()["orders"]) == 1
    c = http.post(f"/api/orders/{o['order_id']}/cancel", json={"reason": "changed mind"}, headers=auth(tok)).json()
    assert c["status"] == "CANCELLED" and c["status_history"][-1]["to"] == "CANCELLED"
    r = http.post(f"/api/orders/{o['order_id']}/cancel", json={}, headers=auth(tok))
    assert r.status_code == 409 and r.json()["error"]["code"] == "NOT_CANCELLABLE"



def test_multi_restaurant_order_end_to_end(http):
    tok = make_token(http, diet="veg", budget=3000, city="Delhi")
    rs = http.get("/api/restaurants", params={"limit": 20}, headers=auth(tok)).json()["restaurants"][:2]
    dishes = [http.get(f"/api/restaurants/{r['restaurant_id']}/menu", params={"eligible_only": True},
                       headers=auth(tok)).json()["dishes"][0] for r in rs]
    for d in dishes:
        assert http.post("/api/cart/items", json={"dish_id": d["dish_id"], "quantity": 1},
                         headers=auth(tok)).status_code == 200
    p = http.post("/api/orders/preview", headers=auth(tok)).json()
    assert p["multi_restaurant"] and len(p["restaurants"]) == 2
    http.post(f"/api/confirmations/{p['confirmation_id']}/approve", json={}, headers=auth(tok))
    o = http.post("/api/orders", json={"confirmation_id": p["confirmation_id"]}, headers=auth(tok)).json()
    assert o["status"] == "PLACED" and len(o["restaurants"]) == 2 and o["total"] == p["total"]
    assert {i["restaurant_id"] for i in o["items"]} == {r["restaurant_id"] for r in rs}
    assert http.get("/api/cart", headers=auth(tok)).json()["is_empty"]


def test_closed_restaurant_blocks_a_mixed_cart(http):
    """Every restaurant in the cart must be open: R013 (is_open=false) cannot ride along with an open one."""
    tok = make_token(http, diet="nonveg", budget=3000, city="Bengaluru")
    r = http.post("/api/cart/items", json={"dish_id": "D0302", "quantity": 1}, headers=auth(tok))
    assert r.json()["error"]["code"] == "RESTAURANT_CLOSED"


def test_health_reports_official_catalogue(http):
    c = http.get("/api/health").json()["catalogue"]
    assert c["restaurants"] == 120 and c["dishes"] == 3000 and c["extra_restaurants"] == 0 and c["official"] is True


def test_fixtures_are_invisible_outside_tests(monkeypatch):
    from types import SimpleNamespace

    from app.services import catalog
    fx, real = SimpleNamespace(is_fixture=True), SimpleNamespace(is_fixture=False)
    monkeypatch.setattr(catalog, "get_settings", lambda: SimpleNamespace(include_fixtures=False))
    assert catalog.hidden(fx) and not catalog.hidden(real) and catalog.hidden(None)
    monkeypatch.setattr(catalog, "get_settings", lambda: SimpleNamespace(include_fixtures=True))
    assert not catalog.hidden(fx)
