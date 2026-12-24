"""Genie agent: an explicit LangGraph state machine.

understand -> route -> {clarify | search | select | quantity | swap | remove | approve | decline | track |
                        cancel | view_cart | clear_cart | accept_pending | smalltalk} -> (preview) -> END

The LLM (if configured) only extracts a structured TurnIntent. Which MCP tools run, in what order, and whether
an order may be placed is decided by this code. Order approval comes only from the deterministic gate in nlu.py,
and is recorded in the backend before place_order is called.
"""
from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from app.agent import nlu
from app.agent.nlu import TurnIntent
from app.catalog_text import fmt_inr
from app.db import session_scope
from app.errors import DomainError
from app import safety
from app.services import orders as order_svc
from app.services.catalog import SPICE_NAMES

DIET_RANK = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}
RETRY_PREVIEW_CODES = {"CONFIRMATION_EXPIRED", "CONFIRMATION_INVALIDATED"}


class GenieState(TypedDict, total=False):
    lang: str                       # "en" or "hinglish" (follows the user's latest message)
    history: list[dict]
    message: str
    intent: dict
    constraints: dict
    candidates: list[dict]
    cart_items: list[dict]
    last_dish_id: str | None
    pending_confirmation: dict | None
    pending_add: dict | None
    auto_picked: str | None          # dish Genie added by itself ("order something…"); picking another option swaps
    cart_restaurant_id: str | None
    awaiting: str | None
    clarify_count: int
    last_order_id: str | None
    group_code: str | None
    reply: str
    cards: list[dict]


def _rt(config: RunnableConfig) -> dict:
    return config["configurable"]


def T(state: GenieState, en: str, hi: str) -> str:
    """Reply in Hinglish when the user wrote Hinglish."""
    return hi if state.get("lang") == "hinglish" else en


# ------------------------------------------------------------------------------------------- helpers

def _stricter(a: str | None, b: str | None) -> str | None:
    if not a:
        return b
    if not b:
        return a
    return a if DIET_RANK[a] >= DIET_RANK[b] else b


def _spice_bounds(spice: str | None) -> tuple[int | None, int | None]:
    # dataset scale: 0 none, 1 mild, 2 medium, 3 spicy, 4 very spicy, 5 extra hot
    return {"spicy": (3, None), "very_spicy": (4, None), "mild": (None, 1), "less_spicy": (None, 2)}.get(spice or "",
                                                                                                         (None, None))


def _cart_items_from(result: dict | None) -> list[dict]:
    return [{"dish_id": i["dish_id"], "name": i["name"], "quantity": i["quantity"], "unit_price": i["unit_price"],
             "spice_level": i.get("spice_level")} for i in (result or {}).get("items", [])]


def _find_cart_item(state: GenieState, target: str | None) -> dict | None:
    items = state.get("cart_items") or []
    if not items:
        return None
    if target:
        tw = set(re.findall(r"[a-z]{3,}", target.lower()))
        scored = sorted(items, key=lambda i: -len(tw & set(re.findall(r"[a-z]{3,}", i["name"].lower()))))
        if tw & set(re.findall(r"[a-z]{3,}", scored[0]["name"].lower())):
            return scored[0]
    last = state.get("last_dish_id")
    return next((i for i in items if i["dish_id"] == last), items[-1])


def _err(out: dict) -> tuple[str, str]:
    e = out.get("error") or {}
    return e.get("code", "ERROR"), e.get("message", "Something went wrong.")


def _explain_violation(out: dict) -> str:
    code, msg = _err(out)
    friendly = {
        "ALLERGEN_PRESENT": "I can't add that: it contains something you're allergic to.",
        "ALLERGEN_UNKNOWN": "I can't add that: its allergen information is missing, so I can't treat it as safe.",
        "DIET_MISMATCH": "I can't add that: it doesn't match your dietary preference.",
        "DIET_UNVERIFIED": "I can't add that: its dietary classification isn't verified.",
        "RESTAURANT_CLOSED": "That restaurant isn't accepting orders right now.",
        "OVER_BUDGET": "That would take the order over your budget.",
    }
    return f"{friendly.get(code, '')} ({msg})".strip()


def format_cart(cart: dict) -> str:
    def line(i):
        return f"• {i['name']} × {i['quantity']} — {fmt_inr(i['line_total'])}"
    groups = cart.get("restaurants") or []
    if len(groups) > 1:   # one section per restaurant
        return "\n".join(f"**{g['name']}**\n" + "\n".join(line(i) for i in cart.get("items", [])
                                                         if i.get("restaurant_id") == g["restaurant_id"])
                         for g in groups)
    title = (cart.get("restaurant") or {}).get("name")
    return (f"**{title}**\n" if title else "") + "\n".join(line(i) for i in cart.get("items", []))


def format_preview(p: dict, lang: str = "en") -> str:
    def line(i):
        return f"• {i['name']} × {i['quantity']} @ {fmt_inr(i['unit_price'])} = {fmt_inr(i['line_total'])}"
    groups = p.get("restaurants") or []
    fee = fmt_inr(p["delivery_fee"]) if p["delivery_fee"] else "free"
    if len(groups) > 1:
        parts = []
        for g in groups:
            ls = "\n".join(line(i) for i in p["items"] if i.get("restaurant_id") == g["restaurant_id"])
            gfee = fmt_inr(g["delivery_fee"]) if g["delivery_fee"] else "free delivery"
            parts.append(f"*{g['name']}* (~{g['eta_minutes']} min, delivery {gfee})\n{ls}")
        text = (f"**Order preview — {len(groups)} restaurants**\n" + "\n".join(parts) + "\n"
                f"Subtotal {fmt_inr(p['subtotal'])} · Delivery {fee} · Platform fee {fmt_inr(p['platform_fee'])}\n"
                f"**Total {fmt_inr(p['total'])}** · Everything arrives in ~{p['estimated_delivery_minutes']} min "
                f"(each restaurant delivers separately)\n\n")
    else:
        items = "\n".join(line(i) for i in p["items"])
        text = (f"**Order preview — {p['restaurant']['name']}**\n{items}\n"
                f"Subtotal {fmt_inr(p['subtotal'])} · Delivery {fee} · Platform fee {fmt_inr(p['platform_fee'])}\n"
                f"**Total {fmt_inr(p['total'])}** · Estimated delivery ~{p['estimated_delivery_minutes']} min\n\n")
    if lang == "hinglish":
        if p.get("requires_high_value_ack"):
            text += (f"Ye order {fmt_inr(p['high_value_threshold'])} se zyada ka hai, isliye do baar confirm karna hoga. "
                     f"Shuru karne ke liye **\"haan, order kar do\"** likhiye.")
        else:
            text += "Confirm karne ke liye **\"haan, order kar do\"** likhiye, ya batayiye kya badalna hai."
    elif p.get("requires_high_value_ack"):
        text += (f"This order is above {fmt_inr(p['high_value_threshold'])}, so I'll need two confirmations. "
                 f"Reply **\"yes, place the order\"** to start.")
    else:
        text += "Reply **\"yes, place the order\"** to confirm, or tell me what to change."
    return text


async def _preview(state: GenieState, rt: dict, prefix: str = "") -> GenieState:
    out = await rt["mcp"].call("preview_order")
    if not out.get("ok"):
        code, msg = _err(out)
        state["pending_confirmation"] = None
        state["awaiting"] = None
        state["reply"] = (prefix + "\n\n" if prefix else "") + f"I couldn't prepare the order preview: {msg}"
        return state
    p = out["result"]
    state["pending_confirmation"] = {"id": p["confirmation_id"], "total": p["total"],
                                     "requires_hv": p["requires_high_value_ack"], "expires_at": p["expires_at"]}
    state["awaiting"] = "approval"
    state["cart_items"] = _cart_items_from(p)
    state["cart_restaurant_id"] = (p.get("restaurant") or {}).get("restaurant_id")
    state.setdefault("cards", []).append({"type": "preview", "data": p})
    state["reply"] = (prefix + "\n\n" if prefix else "") + format_preview(p, state.get("lang", "en"))
    return state


async def _add(state: GenieState, rt: dict, dish_id: str, quantity: int, mode: str = "add",
               allow_over: bool = False, replace: bool = False) -> dict:
    c = state.get("constraints") or {}
    out = await rt["mcp"].call("add_to_cart", {
        "dish_id": dish_id, "quantity": quantity, "mode": mode, "budget": c.get("budget"),
        "allow_over_budget": allow_over or None, "replace_cart": replace or None, "diet": c.get("diet"),
        "exclude_allergens": c.get("exclude_allergens") or None})
    if out.get("ok"):
        state["cart_items"] = _cart_items_from(out["result"])
        state["cart_restaurant_id"] = ((out["result"].get("restaurant") or {}).get("restaurant_id")
                                       if state["cart_items"] else None)
        state["last_dish_id"] = dish_id
    return out


def _ask_replace(state: GenieState, dish: dict, qty: int, prefix: str = "") -> GenieState:
    state["pending_add"] = {"dish_id": dish["dish_id"], "quantity": qty, "name": dish.get("name"), "replace": True}
    state["awaiting"] = "replace_cart"
    state["reply"] = (prefix + "\n\n" if prefix else "") + T(
        state, f"Your cart has items from another restaurant. Replace them with {dish.get('name')}? (yes/no)",
        f"Cart mein doosre restaurant ka khana hai. Use hata kar {dish.get('name')} daal dun? (haan/nahi)")
    return state


async def _add_then_preview(state: GenieState, rt: dict, dish: dict, qty: int, prefix: str = "",
                            mode: str = "add") -> GenieState:
    out = await _add(state, rt, dish["dish_id"], qty, mode)
    if out.get("ok"):
        return await _preview(state, rt, prefix)
    # the success prefix ("Added…/Updated…") would be false now; keep only search context if present
    prefix = prefix.split("\n\nI've added")[0] if "\n\nI've added" in prefix else ""
    code, msg = _err(out)
    if code == "CART_RESTAURANT_CONFLICT":       # cart changed outside the chat (e.g. the cart panel)
        return _ask_replace(state, dish, qty, prefix)
    if code == "OVER_BUDGET":
        state["pending_add"] = {"dish_id": dish["dish_id"], "quantity": qty, "name": dish.get("name"),
                                "mode": mode, "allow_over": True}
        state["awaiting"] = "over_budget"
        total = (out.get("error") or {}).get("details", {}).get("total_would_be")
        limit = (out.get("error") or {}).get("details", {}).get("budget_limit")
        state["reply"] = (prefix + "\n\n" if prefix else "") + \
            f"That would make the total {fmt_inr(total)}, above your budget of {fmt_inr(limit)}. " \
            f"Should I go over budget? (yes/no)"
        return state
    state["reply"] = (prefix + "\n\n" if prefix else "") + _explain_violation(out)
    return state


# ------------------------------------------------------------------------------------------- nodes

async def understand(state: GenieState, config: RunnableConfig) -> GenieState:
    rt = _rt(config)
    text = state["message"]
    state["cards"] = []
    state["lang"] = "hinglish" if nlu.is_hinglish(text) else "en"
    pending = state.get("pending_confirmation")
    awaiting = state.get("awaiting")
    # 1. deterministic approval gate (never the LLM)
    if pending and awaiting == "hv_ack":
        if nlu.high_value_ack_verdict(text, pending["total"]):
            state["intent"] = {"action": "approve", "hv_ack": True}
            return state
    elif pending and awaiting == "approval" and nlu.approval_verdict(text):
        state["intent"] = {"action": "approve"}
        return state
    # 2. intent extraction: LLM if configured, else deterministic rules
    heur = nlu.heuristic_intent(text, state)
    intent: TurnIntent = heur
    if rt.get("llm") is not None:
        try:
            intent = await nlu.llm_intent(rt["llm"], text, state, state.get("history", []), rt["usage"], rt["model"])
            from app.agent import llm as llm_mod
            llm_mod.report_success()
            # the "just browsing" signal comes from the rules; keep it so a browse request isn't met with a question
            if heur.target == "browse" and intent.action == "search" and not intent.order_now and not intent.target:
                intent.target = "browse"
            # deterministic safety net: the LLM can add restrictions but never drop ones the rules found
            intent.exclude_allergens = sorted(set(intent.exclude_allergens) | set(heur.exclude_allergens))
            intent.diet = _stricter(intent.diet, heur.diet)
            # the LLM sometimes drops a slot the rules caught (e.g. Hinglish "teekha" -> spice, "300 ke andar"
            # -> budget); fill only empty slots so the LLM's own reading still wins when it has one
            if intent.action in ("search", heur.action):
                for slot in ("spice", "budget", "max_eta_minutes", "cuisine", "quantity"):
                    if getattr(intent, slot) in (None, "") and getattr(heur, slot) not in (None, ""):
                        setattr(intent, slot, getattr(heur, slot))
            if heur.action in ("track", "cancel_order", "decline", "accept_over_budget", "group_start",
                               "group_status", "group_checkout") and \
                    intent.action in ("smalltalk", "search"):
                intent.action = heur.action
            if heur.action == "usual":            # "my usual" / "same as last time" is matched deterministically
                intent = heur
        except Exception as e:  # provider/parse failure -> rules
            from app.agent import llm as llm_mod
            rt["usage"].errors.append(f"llm_intent_failed: {type(e).__name__}: {str(e)[:160]}")
            llm_mod.report_failure(e)
            intent = heur
    d = intent.model_dump()
    if d["action"] == "approve":
        d["action"] = "approval_unclear"  # only the gate can approve
    state["intent"] = d
    return state


def route(state: GenieState) -> str:
    a = state["intent"]["action"]
    return {"search": "search", "clarify_answer": "search", "select": "select", "set_quantity": "quantity",
            "change_quantity": "quantity", "swap": "swap", "remove": "remove", "approve": "approve",
            "decline": "decline", "track": "track", "cancel_order": "cancel", "view_cart": "view_cart",
            "clear_cart": "clear_cart", "accept_over_budget": "accept_pending",
            "group_start": "group", "group_status": "group", "group_checkout": "group",
            "approval_unclear": "approval_unclear", "usual": "usual"}.get(a, "smalltalk")


async def search(state: GenieState, config: RunnableConfig) -> GenieState:
    rt = _rt(config)
    it = state["intent"]
    prev = state.get("constraints") or {}
    if it["action"] == "clarify_answer":
        c = {**prev, **{k: v for k, v in it.items() if v not in (None, [], False) and k != "action"}}
        c["order_now"] = bool(prev.get("order_now") or it.get("order_now"))
    else:
        c = {k: v for k, v in it.items() if v not in (None, [], False) and k != "action"}
        state["clarify_count"] = 0
    # restrictions stated earlier in this conversation stay in force (only ever stricter)
    c["diet"] = _stricter(prev.get("diet"), c.get("diet"))
    c["exclude_allergens"] = sorted(set(prev.get("exclude_allergens") or []) | set(c.get("exclude_allergens") or []))
    state["constraints"] = c
    vague = not any(c.get(k) for k in ("query", "cuisine", "spice", "budget", "max_eta_minutes", "restaurant",
                                       "diet", "exclude_allergens", "cheaper"))
    browsing = it.get("target") == "browse" and it["action"] == "search"
    c.pop("target", None)
    if vague and browsing:
        sug = await _suggestions(state, rt)
        if sug:
            return sug
    if vague and not browsing and state.get("clarify_count", 0) == 0:
        state["clarify_count"] = 1
        state["awaiting"] = "clarify"
        hint = await _context_hint(state, rt)
        state["reply"] = (hint + " " if hint else "") + T(
            state, "What are you in the mood for — a dish (biryani, dosa, paneer…) or a cuisine — and roughly what budget?",
            "Kya khane ka mann hai — koi dish (biryani, dosa, paneer…) ya cuisine — aur budget kitna rakhein?")
        return state
    state["awaiting"] = None
    profile = rt["profile"]
    explicit_budget = c.get("budget")                  # said in this request: a hard filter
    budget = explicit_budget or profile["default_budget"]  # profile default: soft, the cart asks before going over
    qty = int(c.get("quantity") or 1)
    lo, hi = _spice_bounds(c.get("spice"))
    # Minimum delivery (₹25) + platform fee (₹5) is ₹30 below the free-delivery threshold; subtract it
    # when filtering restaurants so the top results actually have dishes that fit after fees.
    search_budget = explicit_budget - 30 if (explicit_budget is not None and 35 < explicit_budget < 499) else budget
    base = {"city": c.get("city"), "cuisine": c.get("cuisine"), "max_eta_minutes": c.get("max_eta_minutes"),
            "max_budget": search_budget, "min_spice": lo, "max_spice": hi, "diet": c.get("diet"),
            "exclude_allergens": c.get("exclude_allergens") or None, "limit": 12}
    notes = []
    guessed = False          # True when options are not exactly what was asked -> show them, never auto-add
    if c.get("restaurant"):
        named = await rt["mcp"].call("search_restaurants", {**base, "query": c.get("query"),
                                                            "restaurant_name": c["restaurant"], "limit": 3})
        nr = named.get("result") if named.get("ok") else None
        if nr and nr.get("requested_restaurant_found") and nr["count"]:
            out = named
        elif nr and nr.get("requested_restaurant_found") and nr.get("requested_restaurant_closed"):
            names = ", ".join(x["name"] for x in nr["requested_restaurant_closed"])
            notes.append(T(state, f"{names} is closed right now, so it can't take orders.",
                           f"{names} abhi band hai, wahan se order nahi ho sakta."))
            guessed = True
            out = await rt["mcp"].call("search_restaurants", {**base, "query": c.get("query")})
        elif nr and nr["count"] and all(r.get("name_match") == "number" for r in nr["restaurants"]):
            alt = nr["restaurants"][0]
            notes.append(f"I couldn't find a restaurant called \"{c['restaurant']}\" in {nr.get('city')}. "
                         f"The closest match by number is **{alt['name']}** ({', '.join(alt['cuisines'])}) — "
                         f"here is what fits you there:")
            guessed = True
            out = named
        else:
            notes.append(f"I couldn't find an open restaurant called \"{c['restaurant']}\" that fits your needs"
                         f"{' in ' + nr['city'] if nr and nr.get('city') else ''}, so here are other options.")
            guessed = True
            out = await rt["mcp"].call("search_restaurants", {**base, "query": c.get("query")})
    else:
        out = await rt["mcp"].call("search_restaurants", {**base, "query": c.get("query")})
    if out.get("ok") and out["result"]["count"] == 0 and c.get("query") and c.get("cuisine"):
        out = await rt["mcp"].call("search_restaurants", {**base, "query": c.get("query"), "cuisine": None})
    if out.get("ok") and out["result"]["count"] == 0 and c.get("cuisine") and not c.get("query"):
        ex = out["result"].get("excluded_counts", {})
        cu = c["cuisine"].title()
        reason = (f"no {cu} restaurant in {out['result'].get('city')} is open and has a dish that fits your diet "
                  f"and allergies" + (f" (every {cu} dish there contains something you're avoiding)"
                                      if ex.get("no_eligible_dish") else ""))
        notes.append(T(state, f"I can't find {cu} food for you: {reason}. Here are safe alternatives instead.",
                       f"{cu} khana aapke liye nahi mila: {reason}. Ye safe options hain."))
        guessed = True
        base["cuisine"] = None
        out = await rt["mcp"].call("search_restaurants", {**base, "query": None})
    query_missing = False
    if out.get("ok") and out["result"]["count"] == 0 and c.get("query"):
        query_missing = True
        guessed = True
        notes.append(T(state, f"I couldn't find \"{c['query']}\" that fits your diet, allergies, budget and timing"
                              f" — here are the closest options instead.",
                       f"\"{c['query']}\" aapki zaroorat ke hisaab se nahi mila — ye milte-julte options hain."))
        rname = c["restaurant"] if c.get("restaurant") and out["result"].get("requested_restaurant_found") else None
        out, partial = {"ok": False}, None
        for w in _head_words(c["query"]):
            o = await rt["mcp"].call("search_restaurants", {**base, "query": w, "restaurant_name": rname})
            if o.get("ok") and o["result"]["count"]:
                out, partial = o, w
                break
        if partial is None:
            out = await rt["mcp"].call("search_restaurants", {**base, "query": None, "restaurant_name": rname})
    if not out.get("ok"):
        state["reply"] = f"Search failed: {_err(out)[1]}"
        return state
    res = out["result"]
    if query_missing:
        why = _why_not(c["query"], res.get("applied_diet"), res.get("applied_allergens") or [])
        if why:
            notes[notes.index(next(n for n in notes if c["query"] in n))] = T(
                state, f"I can't order {c['query']} for you: {why}. Here are safe alternatives instead.",
                f"{c['query']} aapke liye theek nahi: {why}. Ye safe options hain.")
    if res["count"] == 0:
        ex = res.get("excluded_counts", {})
        why = []
        if ex.get("closed"):
            why.append("some restaurants are closed right now")
        if ex.get("eta"):
            why.append(f"some are too far to arrive within {c.get('max_eta_minutes')} minutes")
        if ex.get("no_eligible_dish"):
            why.append("the rest have nothing that fits your diet, allergies and budget")
        state["candidates"] = []
        unverifiable = safety.untracked(res.get("applied_allergens"))
        notes = [n for n in notes if "instead" not in n and "closest" not in n]   # no alternatives to show
        what = f"\"{c['query']}\" or anything similar" if c.get("query") else "anything"
        state["reply"] = (" ".join(notes) + "\n\n" if notes else "") + \
            (f"I couldn't find {what} in {res.get('city')} that meets all your requirements"
             + (f": {', '.join(why)}" if why else "") +
             ". I won't relax your diet or allergy rules — would you like to raise the budget, allow "
             "more delivery time, or try another dish?")
        if unverifiable:
            state["reply"] += (f"\n\nNote: the menu data doesn't record {', '.join(unverifiable)}, so I can't "
                               f"confirm any dish is free of it. Please check with the restaurant, or remove it from "
                               f"your profile if it isn't a strict allergy.")
        return state
    rests = res["restaurants"]
    dishes = []
    q = (partial if query_missing and partial else None) if query_missing else c.get("query")
    found_rests = 0
    def _menu_args(r):
        return {"restaurant_id": r["restaurant_id"], "eligible_only": True, "max_price": budget, "min_spice": lo,
                "max_spice": hi, "query": q, "cuisine": base["cuisine"], "diet": c.get("diet"),
                "exclude_allergens": c.get("exclude_allergens") or None}

    # stop once 2 restaurants (when ordering now -> ≤ 5 tool calls total) or 3 (browsing) have a dish that fits.
    need = 2 if c.get("order_now") else 3
    pending = list(rests[:6])
    while pending and found_rests < need:
        batch, pending = pending[:need - found_rests], pending[need - found_rests:]
        menus = await asyncio.gather(*(rt["mcp"].call("get_menu", _menu_args(r)) for r in batch))
        for r, m in zip(batch, menus):
            if not m.get("ok"):
                continue
            before = len(dishes)
            mr = m["result"]
            for d in mr["dishes"]:
                sub = d["price"] * qty
                est = sub + (mr["delivery_fee_below_free_threshold"] if sub < mr["free_delivery_above"] else 0) + \
                    mr["platform_fee"]
                if explicit_budget is not None and est > explicit_budget:
                    continue
                if budget is not None and explicit_budget is None and d["price"] + (est - sub) > budget:
                    continue      # even one portion is over the profile budget; more portions -> the cart will ask
                if c.get("max_eta_minutes") and d.get("eta_minutes", 0) > c["max_eta_minutes"]:
                    continue   # restaurant fits, but this dish's prep time would break the ETA limit
                words = set(re.findall(r"[a-z]{3,}", (c.get("query") or "").lower()))
                score = 3 * len(words & set(re.findall(r"[a-z]{3,}", d["name"].lower())))
                score += (r["rating"] or 3.5) / 5 + (d.get("rating") or 3.5) / 5 + \
                    (1 - min(est / max(budget or 1000, 1), 2)) * (1.5 if c.get("cheaper") else 0.5)
                score -= r["eta_minutes"] / 120
                if c.get("spice") in ("spicy", "very_spicy"):
                    score += (d["spice_level"] or 0) * 0.3
                if d["course"] in ("Dessert",) and not re.search(r"dessert|sweet|cake|ice", c.get("query") or ""):
                    score -= 1.0
                dishes.append({"dish_id": d["dish_id"], "name": d["name"], "price": d["price"],
                               "spice_level": d["spice_level"], "diet": d["diet"], "allergens": d["allergens"],
                               "restaurant_id": r["restaurant_id"], "restaurant_name": r["name"],
                               "eta_minutes": d.get("eta_minutes") or r["eta_minutes"], "est_total": est,
                               "rating": d.get("rating"),
                               "score": round(score, 3)})
            if len(dishes) > before:
                found_rests += 1
    dishes.sort(key=lambda x: -x["score"])
    picked, seen = [], set()
    for d in dishes:
        if d["restaurant_id"] not in seen:
            picked.append(d)
            seen.add(d["restaurant_id"])
        if len(picked) == 3:
            break
    for d in dishes:
        if len(picked) >= 3:
            break
        if d not in picked:
            picked.append(d)
    state["candidates"] = picked
    if not picked:
        what = f"\"{c['query']}\"" if c.get("query") and not query_missing else "a dish"
        state["reply"] = (f"I found restaurants, but {what} doesn't fit within {fmt_inr(budget)} including delivery"
                          f"{f' for {qty} portions' if qty > 1 else ''}"
                          f"{' and ' + str(c['max_eta_minutes']) + ' min' if c.get('max_eta_minutes') else ''}. "
                          f"Want me to raise the budget or look for something else?" if budget else
                          "I found restaurants, but none of their dishes fits your request right now. "
                          "Want to try something else?")
        return state
    lines = [f"{i + 1}. **{d['name']}** — {fmt_inr(d['price'])} · {d['restaurant_name']} · ~{d['eta_minutes']} min"
             f" · {SPICE_NAMES.get(d['spice_level'], 'spice n/a')} · {d['diet']}" for i, d in enumerate(picked)]
    diet_word = {"veg": "veg ", "jain": "Jain ", "eggetarian": "eggetarian "}.get(res["applied_diet"], "")
    extras = []
    if res["applied_allergens"]:
        extras.append("without " + ", ".join(a.replace("other:", "").replace("_", " ") for a in res["applied_allergens"]))
    if budget:
        extras.append(f"under {fmt_inr(budget)}")
    if c.get("max_eta_minutes"):
        extras.append(f"arriving within {c['max_eta_minutes']} min")
    count = f"{len(picked)} {diet_word}options" if len(picked) > 1 else f"1 {diet_word}option"
    head = (" ".join(notes) + "\n" if notes else "") + \
        f"Here {'are' if len(picked) > 1 else 'is'} {count}" + (f" {', '.join(extras)}" if extras else "") + ":\n" + \
        "\n".join(lines)
    state.setdefault("cards", []).append({"type": "options", "data": picked})
    if c.get("order_now") and not guessed:
        state["auto_picked"] = picked[0]["dish_id"]
        return await _add_then_preview(state, rt, picked[0], qty, head + T(
            state, "\n\nI've added option 1 to your cart. Prefer another? Say \"option 2 instead\", or \"add option 2\" "
                   "to have both.",
            "\n\nOption 1 cart mein daal diya — badalna ho to \"option 2 ki jagah\", saath mein chahiye to "
            "\"option 2 bhi add karo\" boliye."))
    state["auto_picked"] = None
    ask = T(state, "Which one would you like? Tap a card or say \"add option 2\".", "Kaunsa chahiye? Card dabaiye ya \"option 2\" boliye.")
    if c.get("order_now") and guessed:
        ask = T(state, "These aren't exactly what you asked for, so I haven't added anything. "
                       f"Want one of these{f' × {qty}' if qty > 1 else ''}? Say \"add option 1\" (or 2, 3).",
                "Ye bilkul wahi nahi hai jo aapne maanga, isliye maine kuch add nahi kiya. "
                f"Inmein se koi chahiye{f' × {qty}' if qty > 1 else ''}? \"option 1\" (ya 2, 3) boliye.")
    state["reply"] = head + "\n\n" + ask
    return state


def _head_words(query: str) -> list[str]:
    """Fallback words for a multi-word dish, most telling first: the dish type ("biryani") then the rest."""
    words = [w for w in re.findall(r"[a-z]{3,}", query.lower()) if w not in ("special", "combo", "large", "regular")]
    return list(dict.fromkeys(words[::-1]))[:2] if len(words) > 1 else []


NONVEG_WORDS = {"chicken": "chicken", "mutton": "mutton", "fish": "fish", "prawn": "prawns", "crab": "crab",
                "keema": "meat", "rogan": "mutton", "egg": "egg"}


def _why_not(query: str, diet: str | None, allergens: list[str]) -> str:
    """Plain reason a requested dish was excluded, when the request itself names the conflict."""
    words = re.findall(r"[a-z]+", query.lower())
    hits = sorted({a for w in words for a in safety.ALLERGEN_SYNONYMS.get(w, []) + safety.ALLERGEN_SYNONYMS.get(
        w.rstrip("s"), []) if a in allergens})
    if hits:
        return f"it contains {', '.join(h.replace('_', ' ') for h in hits)}, which you're avoiding"
    meat = [NONVEG_WORDS[w.rstrip("s")] for w in words if w.rstrip("s") in NONVEG_WORDS]
    if meat and diet in ("veg", "jain") or (meat and diet == "eggetarian" and meat != ["egg"]):
        return f"it has {meat[0]}, and your diet is {diet}"
    return ""


HINT = {
    "rainy": ("Rainy out — vada pav or a hot pav bhaji?", "Baarish ho rahi hai — vada pav ya garma-garam pav bhaji?"),
    "hot": ("It's hot — maybe something light, like a quinoa salad or fruit custard?",
            "Garmi hai — kuch halka, jaise quinoa salad ya fruit custard?"),
    "cold": ("It's chilly — something warm, like dal makhani or a biryani?",
             "Thand hai — kuch garam, jaise dal makhani ya biryani?"),
}
SLOT_HINT = {"breakfast": ("Good morning!", "Good morning!"), "lunch": ("Lunch time!", "Lunch ka time hai!"),
             "snacks": ("Snack time!", "Chai-nashte ka time!"), "dinner": ("Dinner time!", "Dinner ka time hai!"),
             "late_night": ("Late-night cravings?", "Raat ki bhookh?")}


async def _context_hint(state: GenieState, rt: dict) -> str:
    """One short line from time of day / weather (no commerce tool involved)."""
    try:
        from app.models import Profile
        from app.services import context
        async with session_scope() as s:
            prof = await s.get(Profile, rt["user_id"])
            ctx = await context.context_for(s, prof)
        w = (ctx.get("weather") or {}).get("condition")
        en, hi = HINT.get(w) or SLOT_HINT[ctx["time_slot"]]
        return T(state, en, hi)
    except Exception:
        return ""


async def _suggestions(state: GenieState, rt: dict) -> GenieState | None:
    c = state.get("constraints") or {}
    out = await rt["mcp"].call("suggest_dishes", {"limit": 3, "max_price": c.get("budget")})
    if not out.get("ok") or not out["result"]["suggestions"]:
        return None
    r = out["result"]
    picked = [{**d, "est_total": None, "score": 0} for d in r["suggestions"]]
    state["candidates"] = picked
    state.setdefault("cards", []).append({"type": "options", "data": picked})
    lines = [f"{i + 1}. **{d['name']}** — {fmt_inr(d['price'])} · {d['restaurant_name']} · ~{d['eta_minutes']} min"
             f" · {SPICE_NAMES.get(d['spice_level'], 'spice n/a')} · {d['reason']}" for i, d in enumerate(picked)]
    w = r.get("weather")
    wtxt = f" ({w['condition']}, {round(w['temperature_c'])}°C)" if w and w.get("temperature_c") is not None else ""
    state["reply"] = T(state, f"{r['headline']}{wtxt}. Here are some ideas:\n", f"{r['headline']}{wtxt}. Ye try kijiye:\n") \
        + "\n".join(lines) + T(state, "\n\nWhich one would you like? Tap a card or say \"add option 2\".",
                               "\n\nKaunsa add karoon? (jaise \"option 2\")")
    return state


async def select(state: GenieState, config: RunnableConfig) -> GenieState:
    rt = _rt(config)
    it = state["intent"]
    cands = state.get("candidates") or []
    pick = None
    if it.get("option_index"):
        i = it["option_index"]
        pick = cands[i - 1] if 0 < i <= len(cands) else (cands[-1] if i == -1 and cands else None)
    elif it.get("target"):
        pick = next((c for c in cands if c["name"].lower() == it["target"].lower()), None) or \
            next((c for c in cands if it["target"].lower() in c["name"].lower()), None)
    if not pick:
        state["reply"] = f"Which option do you mean? Pick a number from 1 to {len(cands)}." if cands else \
            "Tell me what you'd like and I'll find options."
        return state
    qty = int(it.get("quantity") or (state.get("constraints") or {}).get("quantity") or 1)
    auto = state.get("auto_picked")
    cart = state.get("cart_items") or []
    said = (state.get("message") or "").lower()
    wants_switch = bool(re.search(r"\b(instead|switch|swap|replace|change (it )?to|rather|ki jagah|badal)\b", said))
    wants_add = bool(re.search(r"\b(add|also|too|as well|and|plus|bhi|daal|daalo)\b", said)) and not wants_switch
    # The cart holds only the option Genie picked by itself: "option 2" / "option 2 instead" means switch,
    # "add option 2" means add it as well (dishes from several restaurants can share one order).
    if auto and pick["dish_id"] != auto and len(cart) == 1 and cart[0]["dish_id"] == auto and not wants_add:
        # The cart holds only the option Genie picked by itself: choosing another option means "this one instead".
        old = next((c for c in cands if c["dish_id"] == auto), {"name": cart[0].get("name", "option 1")})
        qty = int(it.get("quantity") or cart[0].get("quantity") or qty)
        rm = await rt["mcp"].call("remove_from_cart", {"dish_id": auto})
        out = await _add(state, rt, pick["dish_id"], qty, "add") if rm.get("ok") else rm
        state["auto_picked"] = None
        if out.get("ok"):
            return await _preview(state, rt, T(state, f"Switched to **{pick['name']}** × {qty} (instead of {old['name']}).",
                                               f"**{pick['name']}** × {qty} kar diya ({old['name']} ki jagah)."))
        code, _ = _err(out)
        if code == "OVER_BUDGET":
            return await _add_then_preview(state, rt, pick, qty)
        state["reply"] = _explain_violation(out)
        return state
    state["auto_picked"] = None
    return await _add_then_preview(state, rt, pick, qty, f"Added **{pick['name']}** × {qty}.")


async def quantity(state: GenieState, config: RunnableConfig) -> GenieState:
    rt = _rt(config)
    it = state["intent"]
    item = _find_cart_item(state, it.get("target"))
    if not item and not state.get("cart_items"):
        # a new conversation may not know the cart yet: look before asking
        vc = await rt["mcp"].call("view_cart")
        if vc.get("ok"):
            state["cart_items"] = _cart_items_from(vc["result"])
            item = _find_cart_item(state, it.get("target"))
    if not item:
        n = it.get("quantity")
        state["awaiting"] = "clarify"
        state["clarify_count"] = 1
        state["constraints"] = {"quantity": n, "order_now": True} if n else {"order_now": True}
        what = f"{n} of what?" if n else "Which dish do you mean?"
        state["reply"] = T(state, f"{what} Your cart is empty — tell me the dish (e.g. \"paneer tikka\") and I'll "
                                  f"find options{' for ' + str(n) if n else ''}.",
                           f"{'Kaunsi dish ' + str(n) + ' chahiye' if n else 'Kaunsi dish'}? Cart khaali hai — dish ka "
                           f"naam batayiye.")
        return state
    new_q = item["quantity"] + it["quantity_delta"] if it.get("quantity_delta") else it.get("quantity")
    if new_q is None or new_q < 0 or new_q > 20:
        state["reply"] = "How many would you like? (1–20)"
        return state
    if new_q == 0:
        out = await rt["mcp"].call("remove_from_cart", {"dish_id": item["dish_id"]})
        if out.get("ok"):
            state["cart_items"] = _cart_items_from(out["result"])
            if out["result"]["is_empty"]:
                state["pending_confirmation"], state["awaiting"] = None, None
                state["reply"] = f"Removed {item['name']}. Your cart is now empty."
                return state
            return await _preview(state, rt, f"Removed {item['name']}.")
        state["reply"] = _explain_violation(out)
        return state
    return await _add_then_preview(state, rt, {"dish_id": item["dish_id"], "name": item["name"]}, new_q,
                                   f"Updated **{item['name']}** to × {new_q}.", mode="set")


async def swap(state: GenieState, config: RunnableConfig) -> GenieState:
    rt = _rt(config)
    it = state["intent"]
    old = _find_cart_item(state, it.get("target"))
    if not old:
        state["reply"] = "There's nothing in your cart to swap yet."
        return state
    cart = await rt["mcp"].call("view_cart")
    if not cart.get("ok") or cart["result"]["is_empty"]:
        state["reply"] = "Your cart is empty."
        return state
    rest_id = cart["result"]["restaurant"]["restaurant_id"]
    in_cart = {i["dish_id"] for i in cart["result"]["items"]}
    old_line = next((i for i in cart["result"]["items"] if i["dish_id"] == old["dish_id"]), None)
    if not old_line:
        state["reply"] = f"I couldn't find {old['name']} in your cart."
        return state
    args: dict[str, Any] = {"restaurant_id": rest_id, "eligible_only": True,
                            "diet": (state.get("constraints") or {}).get("diet"),
                            "exclude_allergens": (state.get("constraints") or {}).get("exclude_allergens") or None}
    spice = it.get("spice")
    if spice == "less_spicy":
        cur = old_line.get("spice_level") or 0
        if cur == 0:
            state["reply"] = f"{old['name']} already isn't spicy, so there's nothing less spicy to swap to."
            return state
        args["max_spice"] = cur - 1
    elif spice == "mild":
        args["max_spice"] = 1
    elif spice in ("spicy", "very_spicy"):
        args["min_spice"] = 3 if spice == "spicy" else 4
    if it.get("cheaper"):
        args["max_price"] = max(old_line["unit_price"] - 1, 1)
    if it.get("query"):
        args["query"] = it["query"]
    m = await rt["mcp"].call("get_menu", args)
    if not m.get("ok"):
        state["reply"] = f"I couldn't load the menu: {_err(m)[1]}"
        return state
    old_course = old_line.get("course")
    ow = set(re.findall(r"[a-z]{3,}", old["name"].lower()))
    old_base = re.sub(r"\s*\((?:Special|Combo|Regular|Large)\)$", "", old_line.get("name", ""))
    # a size/variant of the same dish is not a substitute
    opts = [d for d in m["result"]["dishes"] if d["dish_id"] not in in_cart
            and re.sub(r"\s*\((?:Special|Combo|Regular|Large)\)$", "", d["name"]) != old_base]
    if not opts:
        state["reply"] = f"{m['result']['name']} has no other dish that meets that request and your restrictions."
        return state
    def swap_score(d: dict) -> float:
        sc = 3 * (d["course"] == old_course) + len(ow & set(re.findall(r"[a-z]{3,}", d["name"].lower())))
        sc -= abs(d["price"] - old_line["unit_price"]) / 200
        if d["course"] == "Dessert" and old_course != "Dessert":
            sc -= 3   # never swap a main for a dessert unless nothing else fits
        return sc
    opts.sort(key=lambda d: -swap_score(d))
    new = opts[0]
    q = old_line["quantity"]
    rm = await rt["mcp"].call("remove_from_cart", {"dish_id": old["dish_id"]})
    if not rm.get("ok"):
        state["reply"] = _explain_violation(rm)
        return state
    out = await _add(state, rt, new["dish_id"], q)
    if not out.get("ok"):
        await _add(state, rt, old["dish_id"], q)  # restore
        state["reply"] = f"I couldn't swap in {new['name']}: {_explain_violation(out)} I kept {old['name']}."
        return state
    return await _preview(state, rt, f"Swapped **{old['name']}** for **{new['name']}** "
                                     f"({SPICE_NAMES.get(new['spice_level'], 'spice n/a')}, {fmt_inr(new['price'])}).")


async def remove(state: GenieState, config: RunnableConfig) -> GenieState:
    rt = _rt(config)
    item = _find_cart_item(state, state["intent"].get("target"))
    if not item:
        state["reply"] = "Your cart is already empty."
        return state
    out = await rt["mcp"].call("remove_from_cart", {"dish_id": item["dish_id"]})
    if not out.get("ok"):
        state["reply"] = _explain_violation(out)
        return state
    state["cart_items"] = _cart_items_from(out["result"])
    if out["result"]["is_empty"]:
        state["pending_confirmation"], state["awaiting"] = None, None
        state["reply"] = f"Removed {item['name']}. Your cart is empty now."
        return state
    return await _preview(state, rt, f"Removed {item['name']}.")


async def approve(state: GenieState, config: RunnableConfig) -> GenieState:
    rt = _rt(config)
    pending = state.get("pending_confirmation")
    if not pending:
        state["reply"] = T(state, "There's no order waiting for approval yet — tell me what you'd like and I'll "
                                  "prepare a preview first.",
                           "Abhi koi order confirm karne ke liye nahi hai — kya chahiye batayiye, pehle preview banata hoon.")
        return state
    hv = bool(state["intent"].get("hv_ack"))
    # record the human approval in the backend (deterministic gate -> backend; the LLM is not involved)
    try:
        async with session_scope() as s:
            await order_svc.approve(s, rt["user_id"], pending["id"], via="genie_gate", high_value_ack=hv)
    except DomainError as e:
        if e.code in RETRY_PREVIEW_CODES:
            return await _preview(state, rt, "That preview is no longer valid (it expired or the cart changed). "
                                             "Here's a fresh one — please confirm again.")
        state["reply"] = f"I couldn't record your approval: {e.message}"
        return state
    if pending["requires_hv"] and not hv:
        state["awaiting"] = "hv_ack"
        state["reply"] = T(state, f"This order totals **{fmt_inr(pending['total'])}**, above ₹2,000. For your safety, "
                                  f"please confirm the amount: reply **\"confirm ₹{pending['total']}\"**.",
                           f"Ye order **{fmt_inr(pending['total'])}** ka hai, ₹2,000 se zyada. Amount confirm karne ke "
                           f"liye **\"confirm ₹{pending['total']}\"** likhiye.")
        return state
    out = await rt["mcp"].call("place_order", {"confirmation_id": pending["id"],
                                               "high_value_ack": True if pending["requires_hv"] else None})
    if not out.get("ok"):
        code, msg = _err(out)
        if code in RETRY_PREVIEW_CODES:
            return await _preview(state, rt, "That preview is no longer valid. Here's a fresh one — please confirm again.")
        state["reply"] = f"The order was not placed: {msg}"
        return state
    o = out["result"]
    state["pending_confirmation"], state["awaiting"], state["cart_items"] = None, None, []
    state["last_order_id"] = o["order_id"]
    state.setdefault("cards", []).append({"type": "order", "data": o})
    names = [r["name"] for r in (o.get("restaurants") or [])] or [o["restaurant"]["name"]]
    who = " and ".join(f"**{n}**" for n in names) if len(names) <= 2 else \
        ", ".join(f"**{n}**" for n in names[:-1]) + f" and **{names[-1]}**"
    state["reply"] = T(state, f"✅ Order placed with {who} — total {fmt_inr(o['total'])}. "
                              f"Order ID `{o['order_id'][:8]}`, status **{o['status']}**, estimated delivery in about "
                              f"{o['eta_minutes']} min. Ask me \"where's my order?\" anytime.",
                       f"✅ Order ho gaya! {who} se, total {fmt_inr(o['total'])}. Order ID "
                       f"`{o['order_id'][:8]}`, status **{o['status']}**, lagbhag {o['eta_minutes']} min mein pahunchega. "
                       f"Status ke liye \"mera order kahan hai?\" poochiye.")
    return state


async def approval_unclear(state: GenieState, config: RunnableConfig) -> GenieState:
    if state.get("pending_confirmation"):
        state["reply"] = T(state, "Just to be sure — should I place this order? Reply **\"yes, place the order\"** to confirm.",
                           "Pakka? Order place karne ke liye **\"haan, order kar do\"** likhiye.")
    else:
        state["reply"] = "There's nothing waiting to be ordered yet. What would you like to eat?"
    return state


async def decline(state: GenieState, config: RunnableConfig) -> GenieState:
    if state.get("awaiting") in ("over_budget", "replace_cart"):
        state["pending_add"], state["awaiting"] = None, None
        state["reply"] = T(state, "OK — I've left your cart as it was.", "Theek hai — cart jaisa tha waisa hi hai.")
        return state
    state["pending_confirmation"], state["awaiting"] = None, None
    state["reply"] = T(state, "No problem — I haven't placed anything. Your cart is saved; tell me what to change.",
                       "Koi baat nahi — maine kuch order nahi kiya. Cart save hai, batayiye kya badalna hai.")
    return state


async def track(state: GenieState, config: RunnableConfig) -> GenieState:
    rt = _rt(config)
    out = await rt["mcp"].call("track_order", {"order_id": state.get("last_order_id")})
    if not out.get("ok"):
        state["reply"] = _err(out)[1]
        return state
    o = out["result"]
    state["last_order_id"] = o["order_id"]
    hist = " → ".join(h["to"] for h in o["status_history"])
    state.setdefault("cards", []).append({"type": "order", "data": o})
    names = " + ".join(r["name"] for r in (o.get("restaurants") or [])) or o["restaurant"]["name"]
    state["reply"] = f"Order `{o['order_id'][:8]}` from {names} is **{o['status']}** ({hist})."
    return state


async def cancel(state: GenieState, config: RunnableConfig) -> GenieState:
    rt = _rt(config)
    oid = state.get("last_order_id")
    if not oid:
        state["reply"] = "I don't see an order in this chat to cancel."
        return state
    out = await rt["mcp"].call("cancel_order", {"order_id": oid, "reason": "cancelled via Genie"})
    if not out.get("ok"):
        state["reply"] = f"I couldn't cancel it: {_err(out)[1]}"
        return state
    state.setdefault("cards", []).append({"type": "order", "data": out["result"]})
    state["reply"] = f"Order `{oid[:8]}` has been cancelled."
    return state


async def view_cart(state: GenieState, config: RunnableConfig) -> GenieState:
    rt = _rt(config)
    out = await rt["mcp"].call("view_cart")
    if not out.get("ok"):
        state["reply"] = _err(out)[1]
        return state
    c = out["result"]
    state["cart_items"] = _cart_items_from(c)
    state["reply"] = "Your cart is empty." if c["is_empty"] else \
        f"{format_cart(c)}\nTotal {fmt_inr(c['total'])}"
    return state


async def clear_cart(state: GenieState, config: RunnableConfig) -> GenieState:
    rt = _rt(config)
    for i in list(state.get("cart_items") or []):
        await rt["mcp"].call("remove_from_cart", {"dish_id": i["dish_id"]})
    state["cart_items"], state["pending_confirmation"], state["awaiting"] = [], None, None
    state["reply"] = "Cleared your cart."
    return state


async def accept_pending(state: GenieState, config: RunnableConfig) -> GenieState:
    rt = _rt(config)
    pa = state.get("pending_add")
    if not pa:
        return await smalltalk(state, config)
    state["pending_add"] = None
    out = await _add(state, rt, pa["dish_id"], pa["quantity"], pa.get("mode", "add"),
                     allow_over=bool(pa.get("allow_over")), replace=bool(pa.get("replace")))
    if not out.get("ok"):
        state["reply"] = _explain_violation(out)
        state["awaiting"] = None
        return state
    return await _preview(state, rt, f"Done — {pa.get('name', 'item')} × {pa['quantity']} is in your cart.")


async def group(state: GenieState, config: RunnableConfig) -> GenieState:
    rt = _rt(config)
    it = state["intent"]
    action = it["action"]
    code = state.get("group_code")
    if action in ("group_status", "group_checkout") and not code:
        state["reply"] = T(state, "There's no group order in this chat yet. Say \"start a group order\" first.",
                           "Is chat mein abhi koi group order nahi hai. Pehle \"group order shuru karo\" boliye.")
        return state
    if action == "group_status":
        out = await rt["mcp"].call("group_order_status", {"code": code})
        if not out.get("ok"):
            state["reply"] = _err(out)[1]
            return state
        g = out["result"]
        state.setdefault("cards", []).append({"type": "group", "data": g})
        people = ", ".join(f"{p['name']} ({p['item_count']})" for p in g["participants"]) or "nobody yet"
        state["reply"] = f"**{g['title']}** — {g['item_count']} item(s), subtotal {fmt_inr(g['subtotal'])}. Added so far: {people}."
        return state
    if action == "group_checkout":
        out = await rt["mcp"].call("checkout_group_order", {"code": code})
        if not out.get("ok"):
            state["reply"] = f"I couldn't check out the group order: {_err(out)[1]}"
            return state
        state["cart_items"] = _cart_items_from(out["result"])
        return await _preview(state, rt, T(state, "Group order locked — everyone's items are in your cart, each checked "
                                                  "against that person's diet and allergies.",
                                           "Group order lock ho gaya — sabke items cart mein hain, har item us "
                                           "insaan ki diet aur allergy ke hisaab se check kiya gaya."))
    # group_start: pick the restaurant from the request, the cart, or the latest recommendations
    rid, rname = None, None
    if it.get("restaurant"):
        sr = await rt["mcp"].call("search_restaurants", {"limit": 20})
        hits = [r for r in (sr.get("result") or {}).get("restaurants", []) if it["restaurant"].lower() in r["name"].lower()]
        if hits:
            rid, rname = hits[0]["restaurant_id"], hits[0]["name"]
    if not rid and state.get("cart_items"):
        vc = await rt["mcp"].call("view_cart")
        r = (vc.get("result") or {}).get("restaurant")
        if r:
            rid, rname = r["restaurant_id"], r["name"]
    if not rid and state.get("candidates"):
        rid, rname = state["candidates"][0]["restaurant_id"], state["candidates"][0]["restaurant_name"]
    if not rid:
        state["reply"] = T(state, "Which restaurant should the group order be from? Search for something first, like "
                                  "\"find biryani\", then say \"start a group order\".",
                           "Kis restaurant se group order karein? Pehle dhoondhiye (jaise \"biryani dikhao\"), phir "
                           "\"group order shuru karo\" boliye.")
        return state
    out = await rt["mcp"].call("create_group_order", {"restaurant_id": rid})
    if not out.get("ok"):
        state["reply"] = f"I couldn't start a group order at {rname}: {_err(out)[1]}"
        return state
    g = out["result"]
    state["group_code"] = g["code"]
    state.setdefault("cards", []).append({"type": "group", "data": g})
    state["reply"] = T(
        state,
        f"Group order started at **{g['restaurant']['name']}**. Share this link — friends add their own items, "
        f"each checked against their own diet and allergies:\n{g['share_url']}\n\nThe link works for 3 hours. "
        f"Say \"who added what?\" anytime, and \"check out the group order\" when everyone's done.",
        f"**{g['restaurant']['name']}** se group order shuru! Ye link share kijiye — dost apne items khud add karenge, "
        f"har item unki apni diet/allergy ke hisaab se check hoga:\n{g['share_url']}\n\nLink 3 ghante chalega. "
        f"Sab ho jaye to \"group order checkout karo\" boliye.")
    return state


def _not_orderable(d: dict) -> str | None:
    if not d.get("eligible"):
        return "; ".join(d.get("ineligible_reasons") or []) or "it no longer fits your diet or allergies"
    if not d.get("open_now"):
        return f"{d['restaurant_name']} is closed right now"
    return None


async def usual(state: GenieState, config: RunnableConfig) -> GenieState:
    """G2 preference memory: 'my usual', 'same as last time', 'what do I usually order?'. Reads the user's own past
    orders through the get_preferences MCP tool, then reorders through add_to_cart + preview_order, so every guardrail
    and the confirmation step apply exactly as for any other order."""
    rt = _rt(config)
    kind = state["intent"].get("usual_kind") or "usual"
    out = await rt["mcp"].call("get_preferences", {"limit": 5})
    if not out.get("ok"):
        state["reply"] = _err(out)[1]
        return state
    p = out["result"]
    favs = p.get("favourites") or []
    if not p.get("order_count") or not favs:
        state["reply"] = T(state, "You haven't ordered with Twiggy yet, so I don't know your usual. "
                                  "Tell me what you'd like, e.g. \"biryani under ₹300\".",
                           "Aapne abhi tak Twiggy se order nahi kiya, isliye aapka usual pata nahi. "
                           "Batayiye kya chahiye, jaise \"300 ke andar biryani\".")
        return state

    if kind == "info":
        lines = []
        for i, d in enumerate(favs[:3], 1):
            why = _not_orderable(d)
            lines.append(f"{i}. **{d['name']}** from {d['restaurant_name']} — ordered {d['times_ordered']}×"
                         f" (usually {d['usual_quantity']})" + (f" · can't order now: {why}" if why else ""))
        cuis = ", ".join(p.get("favourite_cuisines") or [])
        state["reply"] = (T(state, "Here's what you usually order:", "Aap aksar ye order karte hain:") + "\n" +
                          "\n".join(lines) + (f"\n\nFavourite cuisines: {cuis}." if cuis else "") + "\n\n" +
                          T(state, "Say \"order my usual\" to get #1 again, or \"same as last time\" to repeat your "
                                   "last order.",
                            "\"mera usual\" boliye #1 ke liye, ya \"wahi jo pichli baar\" pichla order dobara."))
        return state

    if kind == "last":
        picks = list((p.get("last_order") or {}).get("items") or [])
        head = T(state, "Repeating your last order", "Aapka pichla order dobara")
    else:
        ok = [d for d in favs if not _not_orderable(d)]
        picks = ok[:1] or favs[:1]
        top = picks[0]
        head = T(state, f"Your usual: **{top['name']}** from {top['restaurant_name']} "
                        f"(ordered {top['times_ordered']}×)",
                 f"Aapka usual: **{top['name']}** ({top['restaurant_name']}, {top['times_ordered']} baar order kiya)")
        if top is not favs[0]:
            head = T(state, f"Your top pick, {favs[0]['name']}, can't be ordered right now "
                            f"({_not_orderable(favs[0])}), so here's your next favourite. ", "") + head
    skipped = [(d["name"], _not_orderable(d)) for d in picks if _not_orderable(d)]
    todo = [d for d in picks if not _not_orderable(d)]
    notes = [T(state, f"{n} can't be ordered now: {why}.", f"{n} abhi order nahi ho sakta: {why}.") for n, why in skipped]
    if not todo:
        state["reply"] = head + ". " + " ".join(notes) + " " + T(
            state, "Shall I find something similar instead?", "Kya main kuch milta-julta dhundhun?")
        return state
    prefix = head + "." + (" " + " ".join(notes) if notes else "")
    if len(todo) == 1:          # one dish: the shared path handles budget questions and cart conflicts
        return await _add_then_preview(state, rt, todo[0], int(todo[0].get("usual_quantity") or 1), prefix)
    failed = []
    for d in todo:
        res = await _add(state, rt, d["dish_id"], int(d.get("usual_quantity") or 1))
        if not res.get("ok"):
            failed.append(f"{d['name']}: {_err(res)[1]}")
    if failed:
        prefix += " " + T(state, "Not added — ", "Nahi joda — ") + "; ".join(failed) + "."
    if not state.get("cart_items"):
        state["reply"] = prefix
        return state
    return await _preview(state, rt, prefix)


async def smalltalk(state: GenieState, config: RunnableConfig) -> GenieState:
    state["reply"] = ("I'm Genie — I can find food that fits your diet, allergies, budget and delivery time, build "
                      "your cart and place the order once you confirm. Try: \"something spicy under ₹300 in 30 "
                      "minutes, no peanuts\".")
    return state


def build_graph():
    g = StateGraph(GenieState)
    g.add_node("understand", understand)
    for name, fn in [("search", search), ("select", select), ("quantity", quantity), ("swap", swap),
                     ("remove", remove), ("approve", approve), ("decline", decline), ("track", track),
                     ("cancel", cancel), ("view_cart", view_cart), ("clear_cart", clear_cart),
                     ("accept_pending", accept_pending), ("approval_unclear", approval_unclear), ("group", group),
                     ("usual", usual),
                     ("smalltalk", smalltalk)]:
        g.add_node(name, fn)
        g.add_edge(name, END)
    g.add_edge(START, "understand")
    g.add_conditional_edges("understand", route)
    return g.compile()


GRAPH = build_graph()


async def run_turn(state: dict, message: str, runtime: dict) -> dict:
    state = dict(state or {})
    state["message"] = message
    state.setdefault("history", [])
    out = await GRAPH.ainvoke(state, config={"configurable": runtime, "recursion_limit": 20})
    hist = out.get("history", []) + [{"role": "user", "content": message},
                                     {"role": "assistant", "content": out.get("reply", "")}]
    out["history"] = hist[-12:]
    out.pop("message", None)
    return out


def new_conversation_id() -> str:
    return str(uuid.uuid4())
