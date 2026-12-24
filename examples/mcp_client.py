"""Order food from Twiggy from your own code, over MCP (the same protocol Claude Desktop and Cursor use).

    pip install "mcp==2.3.0"
    python examples/mcp_client.py                                   # live site, a fresh test user
    python examples/mcp_client.py --token tg_...                    # your own account (Profile -> Connect)
    python examples/mcp_client.py --url http://localhost:8000 --dish biryani --budget 400

It searches, adds the first safe dish to the cart, shows the preview and asks YOU before placing the order:
the server refuses place_order without the confirmation id from that exact preview.
"""
from __future__ import annotations

import argparse
import asyncio

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

LIVE = "https://twiggy-two-tau.vercel.app"


async def test_token(base: str, city: str) -> str:
    """A throwaway user for trying things out (the brief's /api/eval/token)."""
    async with httpx2.AsyncClient(timeout=30) as c:
        r = await c.post(f"{base}/api/eval/token", json={"diet": "veg", "allergens": ["peanut"], "city": city,
                                                          "budget": 500})
        r.raise_for_status()
        return r.json()["token"]


class Stop(Exception):
    """A clean, user-facing stop (no traceback)."""


async def main(base: str, token: str | None, dish: str | None, budget: int, city: str, yes: bool) -> None:
    token = token or await test_token(base, city)
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(30.0, read=120.0)) as http, \
            Client(streamable_http_client(f"{base}/mcp/", http_client=http), mode="legacy") as mcp:

        async def call(tool: str, **args) -> dict:
            out = (await mcp.call_tool(tool, args)).structured_content
            if not out.get("ok"):
                raise Stop(f"{tool} refused: {out['error']['code']} - {out['error']['message']}")
            return out["result"]

        tools = [t.name for t in (await mcp.list_tools()).tools]
        print(f"Connected to {base}/mcp · {len(tools)} tools: {', '.join(tools)}")

        found = await call("search_restaurants", max_budget=budget, query=dish)
        print(f"{found['count']} restaurant(s) match (diet {found['applied_diet']}, "
              f"avoiding {', '.join(found['applied_allergens']) or 'nothing'})")
        pick = None
        for r in found["restaurants"]:
            menu = await call("get_menu", restaurant_id=r["restaurant_id"], eligible_only=True,
                              max_price=budget, query=dish)
            if menu["dishes"]:
                pick = (menu["dishes"][0], r["name"])
                break
        if not pick:
            raise Stop("No safe dish fits right now (restaurants may be closed). Try another dish or budget.")
        d, rest = pick
        await call("add_to_cart", dish_id=d["dish_id"], quantity=1, budget=budget)
        p = await call("preview_order")
        print(f"\nPreview: {d['name']} from {rest}\n  subtotal ₹{p['subtotal']} + delivery ₹{p['delivery_fee']} "
              f"+ platform ₹{p['platform_fee']} = ₹{p['total']}  (~{p['estimated_delivery_minutes']} min)")

        if not yes and input("Place this order? [y/N] ").strip().lower() != "y":
            print("Not placed. The cart is kept; the preview expires in 10 minutes.")
            return
        order = await call("place_order", confirmation_id=p["confirmation_id"])
        print(f"Order {order['order_id'][:8]} placed · status {order['status']}")
        track = await call("track_order", order_id=order["order_id"])
        print("Tracking:", " -> ".join(h["to"] for h in track["status_history"]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Order from Twiggy over MCP")
    ap.add_argument("--url", default=LIVE, help="Twiggy base URL (default: the live site)")
    ap.add_argument("--token", help="tg_... token; without it a fresh test user is created")
    ap.add_argument("--dish", help="what to look for, e.g. biryani")
    ap.add_argument("--budget", type=int, default=300, help="max total in rupees")
    ap.add_argument("--city", default="Delhi", help="city for the test user")
    ap.add_argument("--yes", action="store_true", help="place the order without asking (for scripts)")
    a = ap.parse_args()
    try:
        asyncio.run(main(a.url.rstrip("/"), a.token, a.dish, a.budget, a.city, a.yes))
    except BaseException as e:            # anyio wraps errors raised inside the MCP session in ExceptionGroups
        def find(x: BaseException) -> Stop | None:
            if isinstance(x, Stop):
                return x
            for inner in getattr(x, "exceptions", ()):
                if (hit := find(inner)):
                    return hit
            return None
        stop = find(e)
        if stop is None:
            raise
        raise SystemExit(str(stop)) from None
