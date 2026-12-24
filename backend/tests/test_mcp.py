"""MCP server tests using the official MCP Python SDK client over Streamable HTTP against a live server."""
import asyncio
import contextlib
from datetime import timedelta

import httpx
import httpx2
import pytest
from mcp import Client, types
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import func, select, update

from app import clock
from app.db import session_scope
from app.models import Confirmation, Order, ToolCall
from tests.conftest import make_token

TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "remove_from_cart", "view_cart", "preview_order",
         "place_order", "track_order", "cancel_order", "suggest_dishes", "create_group_order", "group_order_status",
         "checkout_group_order", "get_preferences"}


@contextlib.asynccontextmanager
async def mcp_client(server, token, headers=None, elicitation=None):
    h = {"Authorization": f"Bearer {token}", **(headers or {})}
    async with httpx2.AsyncClient(headers=h, timeout=60) as hc:
        async with Client(streamable_http_client(f"{server}/mcp", http_client=hc), mode="legacy",
                          elicitation_callback=elicitation) as c:
            yield c


async def call(c, tool, args=None):
    r = await c.call_tool(tool, args or {})
    return r.structured_content


async def fill_cart(c, budget_ok=True):
    s = await call(c, "search_restaurants", {})
    assert s["ok"] and s["result"]["count"] > 0, s
    for r in s["result"]["restaurants"]:
        m = await call(c, "get_menu", {"restaurant_id": r["restaurant_id"], "eligible_only": True})
        if m["result"]["dishes"]:
            d = m["result"]["dishes"][0]
            a = await call(c, "add_to_cart", {"dish_id": d["dish_id"], "quantity": 1})
            assert a["ok"], a
            return d
    raise AssertionError("no dish")


@pytest.fixture
def tok(http):
    return make_token(http, diet="nonveg", budget=5000)


async def test_tools_listed_with_schemas(server, tok):
    async with mcp_client(server, tok) as c:
        tools = (await c.list_tools()).tools
        assert TOOLS <= {t.name for t in tools}
        for t in tools:
            assert t.input_schema["type"] == "object"
            assert t.output_schema and {"ok", "error", "result"} <= set(t.output_schema["properties"])
            assert t.description
        by = {t.name: t for t in tools}
        assert by["place_order"].annotations.destructive_hint is True
        assert by["search_restaurants"].annotations.read_only_hint is True
        assert "confirmation_id" in by["place_order"].input_schema["required"]


async def test_auth_required(server):
    async with httpx.AsyncClient() as h:
        r = await h.post(f"{server}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                         headers={"accept": "application/json, text/event-stream"})
        assert r.status_code == 401 and "Bearer" in r.headers["www-authenticate"]
        r = await h.post(f"{server}/mcp/", json={}, headers={"authorization": "Bearer tg_forged"})
        assert r.status_code == 401
    with pytest.raises(Exception):
        async with mcp_client(server, "tg_invalid") as c:
            await c.list_tools()


async def test_input_validation(server, tok):
    async with mcp_client(server, tok) as c:
        r = await c.call_tool("add_to_cart", {"dish_id": "x", "quantity": 99})
        assert r.is_error
        r = await c.call_tool("search_restaurants", {"max_eta_minutes": "soon"})
        assert r.is_error
        r = await c.call_tool("place_order", {})
        assert r.is_error
        out = await call(c, "add_to_cart", {"dish_id": "DOES-NOT-EXIST", "quantity": 1})
        assert out["ok"] is False and out["error"]["code"] == "DISH_NOT_FOUND"


async def test_full_flow_and_reuse_rejected(server, tok):
    async with mcp_client(server, tok) as c:
        await fill_cart(c)
        cart = await call(c, "view_cart")
        assert cart["ok"] and cart["result"]["item_count"] == 1
        p = await call(c, "preview_order")
        assert p["ok"] and p["result"]["confirmation_id"].startswith("cnf_") and len(p["result"]["confirmation_id"]) > 30
        cid = p["result"]["confirmation_id"]
        o = await call(c, "place_order", {"confirmation_id": cid})
        assert o["ok"] and o["result"]["status"] == "PLACED"
        again = await call(c, "place_order", {"confirmation_id": cid})
        assert again["ok"] is False and again["error"]["code"] == "CONFIRMATION_ALREADY_USED"
        assert again["error"]["details"]["order_id"] == o["result"]["order_id"]
        t = await call(c, "track_order", {"order_id": o["result"]["order_id"]})
        assert t["ok"] and t["result"]["status"] == "PLACED"
        x = await call(c, "cancel_order", {"order_id": o["result"]["order_id"]})
        assert x["ok"] and x["result"]["status"] == "CANCELLED"
        x2 = await call(c, "cancel_order", {"order_id": o["result"]["order_id"]})
        assert x2["error"]["code"] == "NOT_CANCELLABLE"


async def test_place_without_valid_confirmation(server, tok):
    async with mcp_client(server, tok) as c:
        await fill_cart(c)
        for fake in ("cnf_made_up_by_llm_0000000000", "123456789"):
            out = await call(c, "place_order", {"confirmation_id": fake})
            assert out["ok"] is False and out["error"]["code"] == "INVALID_CONFIRMATION"
    async with session_scope() as s:
        assert (await s.execute(select(func.count()).select_from(Order).where(
            Order.confirmation_id.in_(["cnf_made_up_by_llm_0000000000"])))).scalar() == 0


async def test_cart_change_invalidates_confirmation(server, tok):
    async with mcp_client(server, tok) as c:
        d = await fill_cart(c)
        cid = (await call(c, "preview_order"))["result"]["confirmation_id"]
        await call(c, "add_to_cart", {"dish_id": d["dish_id"], "quantity": 1})
        out = await call(c, "place_order", {"confirmation_id": cid})
        assert out["error"]["code"] == "CONFIRMATION_INVALIDATED"
        cid2 = (await call(c, "preview_order"))["result"]["confirmation_id"]
        assert cid2 != cid
        assert (await call(c, "place_order", {"confirmation_id": cid2}))["ok"]


async def test_expired_confirmation(server, tok):
    async with mcp_client(server, tok) as c:
        await fill_cart(c)
        cid = (await call(c, "preview_order"))["result"]["confirmation_id"]
        async with session_scope() as s:   # simulate the TTL passing
            await s.execute(update(Confirmation).where(Confirmation.id == cid)
                            .values(expires_at=clock.now() - timedelta(hours=2)))
        out = await call(c, "place_order", {"confirmation_id": cid})
        assert out["error"]["code"] == "CONFIRMATION_EXPIRED"
        async with session_scope() as s:
            assert (await s.get(Confirmation, cid)).status.value == "EXPIRED"


async def test_cross_user_confirmation_and_isolation(server, http):
    a, b = make_token(http, diet="nonveg", budget=5000), make_token(http, diet="nonveg", budget=5000)
    async with mcp_client(server, a) as ca, mcp_client(server, b) as cb:
        await fill_cart(ca)
        cid = (await call(ca, "preview_order"))["result"]["confirmation_id"]
        out = await call(cb, "place_order", {"confirmation_id": cid})
        assert out["error"]["code"] == "INVALID_CONFIRMATION"
        assert (await call(cb, "view_cart"))["result"]["is_empty"]
        o = await call(ca, "place_order", {"confirmation_id": cid})
        assert o["ok"]
        t = await call(cb, "track_order", {"order_id": o["result"]["order_id"]})
        assert t["error"]["code"] == "ORDER_NOT_FOUND"
        x = await call(cb, "cancel_order", {"order_id": o["result"]["order_id"]})
        assert x["error"]["code"] == "ORDER_NOT_FOUND"


async def test_concurrent_place_order_creates_one_order(server, tok):
    async with mcp_client(server, tok) as c:
        await fill_cart(c)
        cid = (await call(c, "preview_order"))["result"]["confirmation_id"]

    async def attempt():
        async with mcp_client(server, tok) as cc:
            return await call(cc, "place_order", {"confirmation_id": cid})
    results = await asyncio.gather(*[attempt() for _ in range(10)])
    oks = [r for r in results if r["ok"]]
    assert len(oks) == 1, results
    assert all(r["error"]["code"] == "CONFIRMATION_ALREADY_USED" for r in results if not r["ok"])
    async with session_scope() as s:
        assert (await s.execute(select(func.count()).select_from(Order).where(Order.confirmation_id == cid))).scalar() == 1


async def test_high_value_requires_ack(server, http):
    tok = make_token(http, diet="nonveg", budget=50000)
    async with mcp_client(server, tok) as c:
        s = await call(c, "search_restaurants", {"limit": 20})
        best = max(s["result"]["restaurants"], key=lambda r: r["price_range"][1])
        m = await call(c, "get_menu", {"restaurant_id": best["restaurant_id"], "eligible_only": True})
        d = max(m["result"]["dishes"], key=lambda d: d["price"])
        q = min(20, 2100 // d["price"] + 1)
        assert (await call(c, "add_to_cart", {"dish_id": d["dish_id"], "quantity": q}))["ok"]
        p = (await call(c, "preview_order"))["result"]
        assert p["total"] > 2000 and p["requires_high_value_ack"]
        out = await call(c, "place_order", {"confirmation_id": p["confirmation_id"]})
        assert out["error"]["code"] == "HIGH_VALUE_ACK_REQUIRED"
        out = await call(c, "place_order", {"confirmation_id": p["confirmation_id"], "high_value_ack": True})
        assert out["ok"]


async def test_genie_client_requires_recorded_approval(server, tok):
    async with mcp_client(server, tok, headers={"X-Twiggy-Client": "genie"}) as c:
        await fill_cart(c)
        cid = (await call(c, "preview_order"))["result"]["confirmation_id"]
        out = await call(c, "place_order", {"confirmation_id": cid})
        assert out["error"]["code"] == "APPROVAL_REQUIRED"


async def test_elicitation_accept_and_decline(server, http):
    asked = []

    async def accept(ctx, params):
        asked.append(params.message)
        return types.ElicitResult(action="accept", content={"confirm": True})

    async def decline(ctx, params):
        return types.ElicitResult(action="decline")

    tok = make_token(http, diet="nonveg", budget=5000)
    async with mcp_client(server, tok, elicitation=decline) as c:
        await fill_cart(c)
        cid = (await call(c, "preview_order"))["result"]["confirmation_id"]
        out = await call(c, "place_order", {"confirmation_id": cid})
        assert out["error"]["code"] == "USER_DECLINED"
    async with mcp_client(server, tok, elicitation=accept) as c:
        out = await call(c, "place_order", {"confirmation_id": cid})
        assert out["ok"], out
        assert asked and "Rs" in asked[0]
    async with session_scope() as s:
        assert (await s.get(Confirmation, cid)).approved_via == "mcp_elicitation"


async def test_tool_calls_are_audited(server, http):
    tok = make_token(http)
    async with mcp_client(server, tok, headers={"X-Twiggy-Conversation": "audit-test"}) as c:
        await call(c, "view_cart")
        await call(c, "add_to_cart", {"dish_id": "NOPE", "quantity": 1})
    async with session_scope() as s:
        rows = (await s.execute(select(ToolCall).where(ToolCall.conversation_id == "audit-test")
                                .order_by(ToolCall.id))).scalars().all()
        assert [(r.tool, r.ok) for r in rows] == [("view_cart", True), ("add_to_cart", False)]
        assert rows[1].error_code == "DISH_NOT_FOUND"
