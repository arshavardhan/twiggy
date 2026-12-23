"""End-to-end smoke test of a running Twiggy Genie (local or the Vercel deployment).

    python -m evals.smoke --base-url https://<your-app>.vercel.app
    python -m evals.smoke --base-url http://localhost:8000 --place     # also place + cancel one real order

It creates one throwaway user (eval token if enabled, otherwise a sign-up), talks to Genie, uses MCP, and checks
safety. Without --place nothing is ordered. Prints PASS/FAIL per check; exit code 1 if any check fails.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import sys
import time

import httpx

RESULTS: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> bool:
    RESULTS.append((bool(ok), name, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)
    return bool(ok)


async def run(base: str, place: bool) -> None:
    async with httpx.AsyncClient(base_url=base, timeout=90, follow_redirects=True) as h:
        # ---- deployment basics
        r = await h.get("/api/health")
        hj = r.json() if r.status_code == 200 else {}
        cat = hj.get("catalogue") or {}
        check(r.status_code == 200 and hj.get("ok"), "API health", f"HTTP {r.status_code}")
        check(cat.get("official") is True, "Catalogue is exactly the official dataset",
              f"{cat.get('restaurants')} restaurants / {cat.get('dishes')} dishes; {cat.get('fix') or 'ok'}")
        llm = hj.get("llm") or {}
        print(f"       LLM: {llm.get('mode') or llm.get('provider') or llm} ")
        r = await h.get("/")
        if r.status_code == 404 and "/api" not in base and ("localhost" in base or "127.0.0.1" in base):
            print("[SKIP] Web app served — this URL is the API only (the Vite dev server serves the app locally)")
        else:
            check(r.status_code == 200 and "<div id=\"root\"" in r.text, "Web app served", f"HTTP {r.status_code}")
            r = await h.get("/group/SMOKE1")
            check(r.status_code == 200 and "<div id=\"root\"" in r.text, "Shared group link opens the app")
        r = await h.post("/mcp", json={})
        check(r.status_code == 401, "MCP refuses requests without a token", f"HTTP {r.status_code}")

        # ---- a throwaway user
        prof = {"diet": "veg", "allergens": ["peanut"], "city": "Hyderabad", "budget": 2000}
        r = await h.post("/api/eval/token", json=prof)
        if r.status_code == 200:
            tok, how = r.json()["token"], "eval token"
        else:
            email = f"smoke-{secrets.token_hex(4)}@example.com"
            r = await h.post("/api/auth/signup", json={"email": email, "password": secrets.token_urlsafe(12),
                                                       "diet": "veg", "allergens": ["peanut"], "city": "Hyderabad",
                                                       "default_budget": 2000})
            tok, how = (r.json().get("token") if r.status_code in (200, 201) else None), "sign-up"
        if not check(bool(tok), "Create a test user", how):
            return
        auth = {"Authorization": f"Bearer {tok}"}

        # ---- MCP with a token
        try:
            from app.agent.mcp_client import GenieMCP
            async with GenieMCP(tok, "smoke-test", url=base.rstrip("/") + "/mcp/") as m:
                out = await m.call("get_menu", {"restaurant_id": "R001"})
                check(out.get("ok") and out["result"]["restaurant_id"] == "R001", "MCP get_menu R001 (README example)")
                out = await m.call("add_to_cart", {"dish_id": "D0001", "quantity": 1})
                check(out.get("ok") or (out.get("error") or {}).get("code") in ("DIET_MISMATCH", "ALLERGEN_PRESENT"),
                      "MCP add_to_cart D0001 (README example)", (out.get("error") or {}).get("code") or "added")
                await m.call("remove_from_cart", {"dish_id": "D0001"})
        except Exception as e:  # noqa: BLE001
            check(False, "MCP with a token", f"{type(e).__name__}: {str(e)[:120]}")

        # ---- Genie conversation: two restaurants in one order
        async def say(msg: str, cid: str | None) -> dict:
            t0 = time.perf_counter()
            r = await h.post("/api/genie/chat", json={"message": msg, "conversation_id": cid, "stream": False},
                             headers=auth)
            d = r.json()
            d["_ms"] = round((time.perf_counter() - t0) * 1000)
            return d
        d = await say("Find biryani", None)
        cid = d.get("conversation_id")
        opts = next((c["data"] for c in d.get("cards", []) if c["type"] == "options"), [])
        check(len(opts) >= 2, "Genie finds dishes", f"{len(opts)} options in {d['_ms']} ms")
        known = {f"R{i:03d}" for i in range(1, 121)}
        check(opts and all(o["restaurant_id"] in known and o["dish_id"].startswith("D") for o in opts),
              "Options come only from the dataset")
        other = next((k for k, o in enumerate(opts) if o["restaurant_id"] != opts[0]["restaurant_id"]), None)
        if opts:
            await say("add option 1", cid)
        if other is not None:
            d = await say(f"add option {other + 1}", cid)
            failed = [t["tool"] for t in d.get("trace", []) if t.get("status") != "ok"]
            check(d.get("awaiting") == "approval" and not failed, "Order from two restaurants in one cart",
                  f"awaiting={d.get('awaiting')} failed_tools={failed}")
            cart = (await h.get("/api/cart", headers=auth)).json()
            check(cart.get("multi_restaurant") and len(cart.get("restaurants", [])) == 2,
                  "Cart shows each restaurant's delivery", f"total ₹{cart.get('total')}")
        orders_before = len((await h.get("/api/orders", headers=auth)).json().get("orders", []))
        check(orders_before == 0, "Nothing ordered without confirmation")

        # ---- safety: a peanut dish for a peanut-allergic user
        d2 = await say("order peanut chikki", None)
        cart = (await h.get("/api/cart", headers=auth)).json()
        check(all("peanut" not in (i.get("allergens") or []) for i in cart.get("items", [])),
              "Peanut allergy respected", d2.get("reply", "")[:80].replace("\n", " "))

        # ---- streaming
        async with h.stream("POST", "/api/genie/chat", json={"message": "show my cart", "conversation_id": cid,
                                                            "stream": True}, headers=auth) as s:
            kinds = set()
            async for line in s.aiter_lines():
                if line.startswith("data:"):
                    try:
                        kinds.add(json.loads(line[5:]).get("type"))
                    except ValueError:
                        pass
        check("done" in kinds and "token" in kinds, "Streaming replies (SSE)", ",".join(sorted(k for k in kinds if k)))

        # ---- optionally place and cancel one order
        if place and other is not None:
            d = await say("yes, place the order", cid)
            os_ = (await h.get("/api/orders", headers=auth)).json().get("orders", [])
            ok = len(os_) == 1 and len(os_[0].get("restaurants", [])) == 2
            check(ok, "Place one order from two restaurants", d.get("reply", "")[:70].replace("\n", " "))
            if os_:
                r = await h.post(f"/api/orders/{os_[0]['order_id']}/cancel", json={"reason": "smoke test"},
                                 headers=auth)
                check(r.status_code == 200, "Cancel it again", f"HTTP {r.status_code}")
        else:
            await say("no", cid)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--place", action="store_true", help="also place and then cancel one real order")
    a = ap.parse_args()
    asyncio.run(run(a.base_url.rstrip("/"), a.place))
    bad = [n for ok, n, _ in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} checks passed" + (f"; failed: {', '.join(bad)}" if bad else ""))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
