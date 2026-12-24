"""Preference memory (G2): what this user usually orders, learned from their own past orders.

Read-only and per user (the user comes from the token, never from arguments). Every remembered dish is re-checked
against the user's *current* diet, allergens and the restaurant's opening hours, so a favourite that is no longer
safe or open is reported with the reason instead of being offered. Nothing here adds to the cart: Genie still goes
through add_to_cart (all guardrails) and preview_order (confirmation) like any other order.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app import clock, safety
from app.models import Dish, Order, OrderStatus, Profile
from app.services import catalog

HISTORY_LIMIT = 50          # most recent orders considered


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


async def preferences(s: AsyncSession, user_id, profile: Profile, limit: int = 5) -> dict:
    orders = (await s.execute(
        select(Order).where(Order.user_id == user_id, Order.status != OrderStatus.CANCELLED)
        .order_by(Order.placed_at.desc()).limit(HISTORY_LIMIT))).scalars().all()

    # per dish: in how many orders it appeared, the quantity last ordered, when it was last ordered
    times: Counter[str] = Counter()
    last_qty: dict[str, int] = {}
    last_at: dict[str, datetime] = {}
    for o in orders:                                  # newest first
        seen = set()
        for it in o.items or []:
            did = it.get("dish_id")
            if not did or did in seen:
                continue
            seen.add(did)
            times[did] += 1
            last_qty.setdefault(did, int(it.get("quantity") or 1))
            last_at.setdefault(did, o.placed_at)

    last_ids = [it.get("dish_id") for it in (orders[0].items or [])] if orders else []
    ids = set(times) | set(last_ids)
    dishes = {d.id: d for d in (await s.execute(
        select(Dish).where(Dish.id.in_(ids)).options(selectinload(Dish.restaurant)))).scalars().all()} if ids else {}

    diet, allergens = profile.diet.value, list(profile.allergens or [])
    point = await catalog.delivery_point(s, profile)
    now = clock.now()

    def view(did: str, quantity: int) -> dict | None:
        d = dishes.get(did)
        if d is None:                                 # dish no longer in the catalogue
            return None
        r = d.restaurant
        violations = safety.check_dish(d, diet, allergens)
        open_now = safety.is_open(r.opening_hours, r.accepting_orders, now)
        return {"dish_id": d.id, "name": d.name, "price": d.price, "diet": d.diet.value,
                "spice_level": d.spice_level, "restaurant_id": r.id, "restaurant_name": r.name,
                "times_ordered": times.get(did, 0), "usual_quantity": quantity,
                "last_ordered_at": _iso(last_at.get(did)),
                "eligible": not violations and bool(d.available),
                "ineligible_reasons": [v.message for v in violations] + ([] if d.available else ["dish is unavailable"]),
                "open_now": open_now,
                "eta_minutes": catalog.compute_eta(r, point, d.prep_minutes).eta_minutes}

    ranked = sorted(times, key=lambda k: (-times[k], -(last_at[k].timestamp())))
    favourites = [v for v in (view(k, last_qty.get(k, 1)) for k in ranked[:limit]) if v]

    last_order = None
    if orders:
        o = orders[0]
        items = [v for v in (view(it.get("dish_id"), int(it.get("quantity") or 1)) for it in (o.items or [])) if v]
        last_order = {"order_id": str(o.id), "placed_at": _iso(o.placed_at), "total": o.total, "items": items}

    cuisines = Counter()
    for k, n in times.items():
        d = dishes.get(k)
        if d is not None and d.cuisine:
            cuisines[d.cuisine] += n
    return {"order_count": len(orders), "applied_diet": diet, "applied_allergens": allergens,
            "favourites": favourites, "last_order": last_order,
            "favourite_cuisines": [c for c, _ in cuisines.most_common(3)]}
