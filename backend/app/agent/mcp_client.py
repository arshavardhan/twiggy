"""Genie's MCP client. Genie reaches commerce ONLY through the same /mcp endpoint external assistants use,
authenticated with the end user's own bearer token."""
from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app.config import get_settings

TOOL_LABELS = {
    "search_restaurants": "Searching restaurants",
    "suggest_dishes": "Checking time of day & weather",
    "get_preferences": "Remembering your past orders",
    "create_group_order": "Creating group order link",
    "group_order_status": "Reading group order",
    "checkout_group_order": "Checking out group order (per-person safety checks)",
    "get_menu": "Retrieving menu",
    "add_to_cart": "Adding to cart (diet, allergen & budget checks)",
    "remove_from_cart": "Removing from cart",
    "view_cart": "Reading cart",
    "preview_order": "Generating order preview",
    "place_order": "Placing order",
    "track_order": "Tracking order",
    "cancel_order": "Cancelling order",
}

Emit = Callable[[dict], Awaitable[None]]


def summarize(tool: str, out: dict) -> str:
    if not out.get("ok"):
        e = out.get("error") or {}
        return f"{e.get('code')}: {e.get('message')}"
    r = out.get("result") or {}
    if tool == "search_restaurants":
        al = ", ".join(a.replace("other:", "").replace("_", " ") for a in r.get("applied_allergens") or []) or "none"
        return f"{r.get('count', 0)} restaurant(s) matched · diet {r.get('applied_diet')} · excluding {al}"
    if tool == "suggest_dishes":
        w = r.get("weather") or {}
        wtxt = f", {w.get('condition')} {w.get('temperature_c')}°C" if w else ", weather unavailable"
        return f"{r.get('time_label')}{wtxt} · {len(r.get('suggestions', []))} idea(s)"
    if tool == "get_preferences":
        favs = r.get("favourites") or []
        top = f" · usual: {favs[0]['name']}" if favs else ""
        return f"{r.get('order_count', 0)} past order(s){top}"
    if tool in ("create_group_order", "group_order_status"):
        return f"{r.get('restaurant', {}).get('name')}: {r.get('item_count', 0)} item(s) from " \
               f"{len(r.get('participants', []))} people · {r.get('status')}"
    if tool == "checkout_group_order":
        return f"{r.get('item_count', 0)} item(s) moved to cart, total ₹{r.get('total', 0)}"
    if tool == "get_menu":
        el = sum(1 for d in r.get("dishes", []) if d.get("eligible"))
        return f"{r.get('name')}: {el} eligible dish(es)"
    if tool in ("add_to_cart", "remove_from_cart", "view_cart"):
        return f"{r.get('item_count', 0)} item(s), total ₹{r.get('total', 0)}"
    if tool == "preview_order":
        return f"Preview total ₹{r.get('total')} · confirmation valid {r.get('expires_in_seconds')}s"
    if tool in ("place_order", "track_order", "cancel_order"):
        return f"Order {str(r.get('order_id', ''))[:8]} · {r.get('status')}"
    return "ok"


class GenieMCP:
    def __init__(self, token: str, conversation_id: str, emit: Emit | None = None, url: str | None = None):
        self.token, self.conversation_id, self.emit = token, conversation_id, emit
        self.url = url or get_settings().mcp_target
        self.trace: list[dict] = []
        self._stack: AsyncExitStack | None = None
        self._client: Client | None = None

    async def __aenter__(self) -> GenieMCP:
        self._stack = AsyncExitStack()
        headers = {"Authorization": f"Bearer {self.token}", "X-Twiggy-Client": "genie",
                   "X-Twiggy-Conversation": self.conversation_id}
        url = self.url
        extra = {}
        if url == "asgi":
            # In-process: the request goes through the same ASGI app (auth middleware, MCP server, audit log)
            # exactly as an external client's would, minus the network. Used on serverless deployments.
            from app.main import app as asgi_app
            extra["transport"] = httpx2.ASGITransport(app=asgi_app)
            url = "http://127.0.0.1:8000/mcp/"
        hc = httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(30.0, read=120.0), **extra)
        await self._stack.enter_async_context(hc)
        self._client = await self._stack.enter_async_context(
            Client(streamable_http_client(url, http_client=hc), mode="legacy"))
        return self

    async def __aexit__(self, *exc) -> None:
        if self._stack:
            await self._stack.aclose()

    async def call(self, tool: str, args: dict[str, Any] | None = None) -> dict:
        args = {k: v for k, v in (args or {}).items() if v is not None}
        step = {"tool": tool, "label": TOOL_LABELS.get(tool, tool), "args": args, "status": "running"}
        if self.emit:
            await self.emit({"type": "tool_start", **step})
        t0 = time.perf_counter()
        try:
            res = await self._client.call_tool(tool, args)
            out = res.structured_content or {}
            if res.is_error and not out:
                text = res.content[0].text if res.content else "tool error"
                out = {"ok": False, "error": {"code": "TOOL_ERROR", "message": text[:300]}}
        except Exception as e:  # transport failure
            out = {"ok": False, "error": {"code": "TRANSPORT_ERROR", "message": str(e)[:300]}}
        step.update(status="ok" if out.get("ok") else "error", duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                    summary=summarize(tool, out), error_code=(out.get("error") or {}).get("code"))
        self.trace.append(step)
        if self.emit:
            await self.emit({"type": "tool_end", **step, "result": out.get("result") if tool in (
                "view_cart", "add_to_cart", "remove_from_cart", "preview_order", "place_order", "track_order",
                "cancel_order") else None})
        return out
