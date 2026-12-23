"""Cart operations. Every mutation: row-locks the cart, runs the safety layer, bumps the cart version and
invalidates outstanding confirmations (so a confirmation always refers to the exact cart it previewed)."""
from __future__ import annotations

import uuid

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock, safety
from app.config import get_settings
from app.errors import DomainError, NotFound, SafetyViolation
from app.models import Cart, CartItem, Confirmation, ConfirmationStatus, Dish, Profile, Restaurant
from app.services import catalog


async def get_cart(s: AsyncSession, user_id: uuid.UUID, lock: bool = False) -> Cart:
    q = select(Cart).where(Cart.user_id == user_id)
    if lock:
        q = q.with_for_update()
    cart = (await s.execute(q)).scalar_one_or_none()
    if cart is None:
        cart = Cart(user_id=user_id, version=1, items=[], extra_allergens=[])
        s.add(cart)
        await s.flush()
        if lock:
            cart = (await s.execute(select(Cart).where(Cart.id == cart.id).with_for_update())).scalar_one()
    return cart


async def _invalidate_confirmations(s: AsyncSession, user_id: uuid.UUID) -> None:
    await s.execute(update(Confirmation)
                    .where(Confirmation.user_id == user_id,
                           Confirmation.status.in_([ConfirmationStatus.PENDING, ConfirmationStatus.APPROVED]))
                    .values(status=ConfirmationStatus.INVALIDATED))


async def _touch(s: AsyncSession, cart: Cart) -> None:
    cart.version += 1
    if not cart.items:
        cart.restaurant_id = None
        cart.budget_override = False
        cart.extra_allergens, cart.diet_restriction = [], None
        cart.group_id = None
    await _invalidate_confirmations(s, cart.user_id)
    await s.flush()


def restrictions(profile: Profile, cart: Cart | None = None, diet: str | None = None,
                 exclude_allergens: list[str] | None = None) -> tuple[str, list[str]]:
    """Effective (diet, allergens) = the stricter of profile, cart-level and request-level restrictions."""
    d = profile.diet.value
    if cart is not None and cart.diet_restriction:
        d = catalog.stricter_diet(d, cart.diet_restriction)
    if diet:
        d = catalog.stricter_diet(d, diet)
    a = set(profile.allergens or [])
    if cart is not None:
        a |= set(cart.extra_allergens or [])
    a |= set(safety.normalize_allergens(exclude_allergens))
    return d, sorted(a)


def item_restrictions(profile: Profile, cart: Cart, item: CartItem) -> tuple[str, list[str]]:
    """Group-order items carry the restrictions of the friend they're for; everything else uses the host's
    (profile + cart-level request restrictions)."""
    if item.for_diet is not None:
        return item.for_diet, list(item.for_allergens or [])
    return restrictions(profile, cart)


def check_items(profile: Profile, cart: Cart) -> list[safety.Violation]:
    out: list[safety.Violation] = []
    for it in cart.items:
        out += safety.check_dish(it.dish, *item_restrictions(profile, cart, it))
    return out


async def totals(s: AsyncSession, cart: Cart, profile: Profile) -> dict:
    """Pure computation of the cart's money and ETA. Used by view_cart, preview_order and place_order."""
    """A cart may hold dishes from several restaurants. Each restaurant is its own delivery: its own delivery fee
    (on its own subtotal and distance) and ETA (its slowest dish + its travel time). One platform fee per order;
    the order's ETA is the slowest restaurant's."""
    st = get_settings()
    lines, rests = [], {}
    for it in sorted(cart.items, key=lambda x: (x.added_at or clock.now(), x.dish_id)):
        d = it.dish
        if d.restaurant_id not in rests:
            rests[d.restaurant_id] = await s.get(Restaurant, d.restaurant_id)
        r = rests[d.restaurant_id]
        lines.append({"dish_id": d.id, "name": d.name, "unit_price": d.price, "quantity": it.quantity,
                      "line_total": d.price * it.quantity, "diet": d.diet.value, "jain_friendly": d.jain_friendly,
                      "spice_level": d.spice_level, "allergens": d.allergens,
                      "inferred_allergens": list(d.inferred_allergens or []), "prep_minutes": d.prep_minutes,
                      "course": d.course, "for_names": it.for_names,
                      "restaurant_id": r.id, "restaurant_name": r.name})
    groups, eta = [], None
    if lines:
        point = await catalog.delivery_point(s, profile)
        now = clock.now()
        for rid, r in rests.items():
            ls = [l for l in lines if l["restaurant_id"] == rid]
            sub = sum(l["line_total"] for l in ls)
            e = catalog.compute_eta(r, point, max(l["prep_minutes"] for l in ls))
            groups.append({"restaurant_id": r.id, "name": r.name, "city": r.city, "subtotal": sub,
                           "delivery_fee": catalog.delivery_fee(sub, e.distance_km), "eta_minutes": e.eta_minutes,
                           "distance_km": e.distance_km, "prep_minutes": e.prep_minutes,
                           "is_open": safety.is_open(r.opening_hours, r.accepting_orders, now),
                           "item_count": sum(l["quantity"] for l in ls)})
            if eta is None or e.eta_minutes > eta.eta_minutes:
                eta = e
    subtotal = sum(l["line_total"] for l in lines)
    fee = sum(g["delivery_fee"] for g in groups)
    platform = st.platform_fee if lines else 0
    total = subtotal + fee + platform
    first = next(iter(rests.values()), None)
    return {"lines": lines, "subtotal": subtotal, "delivery_fee": fee, "platform_fee": platform, "total": total,
            "restaurant": first, "restaurants": list(rests.values()), "groups": groups, "eta": eta}


async def cart_view(s: AsyncSession, cart: Cart, profile: Profile) -> dict:
    t = await totals(s, cart, profile)
    rest = t["restaurant"]
    warnings = []
    diet, allergens = restrictions(profile, cart)
    warnings += [v.to_dict() for v in check_items(profile, cart)]
    for g in t["groups"]:
        if not g["is_open"]:
            warnings.append({"code": "RESTAURANT_CLOSED", "message": f"{g['name']} is closed right now."})
    warnings += [v.to_dict() for v in safety.check_cart_totals(t["total"], cart.budget_limit, cart.budget_override)]
    return {
        "cart_version": cart.version,
        "restaurant": ({"restaurant_id": rest.id, "name": rest.name, "city": rest.city} if rest else None),
        "restaurants": t["groups"], "multi_restaurant": len(t["groups"]) > 1,
        "items": t["lines"], "item_count": sum(l["quantity"] for l in t["lines"]),
        "subtotal": t["subtotal"], "delivery_fee": t["delivery_fee"], "platform_fee": t["platform_fee"],
        "total": t["total"], "currency": "INR",
        "estimated_delivery_minutes": t["eta"].eta_minutes if t["eta"] else None,
        "distance_km": t["eta"].distance_km if t["eta"] else None,
        "budget_limit": cart.budget_limit, "budget_override": cart.budget_override,
        "requires_high_value_ack": t["total"] > get_settings().high_value_threshold,
        "group_id": str(cart.group_id) if cart.group_id else None,
        "applied_diet": diet, "applied_allergens": allergens,
        "warnings": warnings, "is_empty": not t["lines"],
    }


async def add_item(s: AsyncSession, user_id: uuid.UUID, profile: Profile, dish_id: str, quantity: int,
                   mode: str = "add", budget: int | None = None, allow_over_budget: bool = False,
                   replace_cart: bool = False, diet: str | None = None,
                   exclude_allergens: list[str] | None = None) -> Cart:
    st = get_settings()
    if mode not in ("add", "set"):
        raise DomainError("INVALID_MODE", "mode must be 'add' or 'set'.")
    if mode == "add" and quantity < 1 or quantity < 0 or quantity > st.max_item_quantity:
        raise DomainError("INVALID_QUANTITY", f"Quantity must be between 1 and {st.max_item_quantity}.")
    if budget is not None and budget <= 0:
        raise DomainError("INVALID_BUDGET", "Budget must be a positive amount in rupees.")
    cart = await get_cart(s, user_id, lock=True)
    dish = await s.get(Dish, dish_id)
    rest = await s.get(Restaurant, dish.restaurant_id) if dish else None
    if not dish or (catalog.hidden(rest) and not any(it.dish_id == dish_id for it in cart.items)):
        raise NotFound("DISH_NOT_FOUND", f"Dish '{dish_id}' not found.")
    if mode == "set" and quantity == 0:
        return await remove_item(s, user_id, dish_id, cart=cart)
    if not safety.is_open(rest.opening_hours, rest.accepting_orders, clock.now()):
        raise SafetyViolation("RESTAURANT_CLOSED", f"{rest.name} is not accepting orders right now.",
                              {"violations": [{"code": "RESTAURANT_CLOSED", "message": f"{rest.name} is closed."}]})
    eff_diet, eff_allergens = restrictions(profile, cart, diet, exclude_allergens)
    violations = safety.check_dish(dish, eff_diet, eff_allergens)
    if violations:
        raise SafetyViolation(violations[0].code, violations[0].message,
                              {"violations": [v.to_dict() for v in violations]})
    # Dishes from several restaurants can share one cart. replace_cart=true still empties the cart first.
    if replace_cart and cart.items:
        for it in list(cart.items):
            cart.items.remove(it)
        cart.budget_override = False
        cart.extra_allergens, cart.diet_restriction = [], None
        cart.group_id = None
    existing = next((it for it in cart.items if it.dish_id == dish_id), None)
    new_qty = quantity if mode == "set" else (existing.quantity if existing else 0) + quantity
    if new_qty > st.max_item_quantity:
        raise DomainError("INVALID_QUANTITY", f"At most {st.max_item_quantity} of one dish per order.")
    if sum(it.quantity for it in cart.items if it.dish_id != dish_id) + new_qty > st.max_cart_items:
        raise DomainError("CART_TOO_LARGE", f"At most {st.max_cart_items} items per order.")
    # budget check on the hypothetical cart
    old_qty = existing.quantity if existing else None
    if existing:
        existing.quantity = new_qty
    else:
        existing = CartItem(cart_id=cart.id, dish_id=dish_id, quantity=new_qty, added_at=clock.now())
        existing.dish = dish
        cart.items.append(existing)
    prev_rest = cart.restaurant_id
    cart.restaurant_id = cart.restaurant_id if cart.restaurant_id and len(cart.items) > 1 else dish.restaurant_id
    limit = budget if budget is not None else (cart.budget_limit or profile.default_budget)
    override = allow_over_budget or cart.budget_override
    t = await totals(s, cart, profile)
    bv = safety.check_cart_totals(t["total"], limit, override)
    if bv:
        # roll back the in-memory change; nothing is persisted
        if old_qty is None:
            cart.items.remove(existing)
        else:
            existing.quantity = old_qty
        cart.restaurant_id = prev_rest
        await s.rollback()
        raise SafetyViolation("OVER_BUDGET", bv[0].message + " Pass allow_over_budget=true only if the user "
                              "explicitly accepts going over budget.",
                              {"violations": [bv[0].to_dict()], "budget_limit": limit, "total_would_be": t["total"]})
    cart.budget_limit = limit
    cart.budget_override = override
    # remember request-level restrictions so preview/place keep enforcing them
    cart.extra_allergens = sorted(set(cart.extra_allergens or []) | set(safety.normalize_allergens(exclude_allergens)))
    if diet:
        cart.diet_restriction = catalog.stricter_diet(cart.diet_restriction or "nonveg", diet)
    # the existing items must also satisfy any newly added restriction
    bad = check_items(profile, cart)
    if bad:
        await s.rollback()
        raise SafetyViolation(bad[0].code, "An item already in your cart conflicts with the new restriction: "
                              + bad[0].message, {"violations": [b.to_dict() for b in bad]})
    await _touch(s, cart)
    return cart


async def remove_item(s: AsyncSession, user_id: uuid.UUID, dish_id: str, cart: Cart | None = None) -> Cart:
    cart = cart or await get_cart(s, user_id, lock=True)
    existing = next((it for it in cart.items if it.dish_id == dish_id), None)
    if not existing:
        raise NotFound("ITEM_NOT_IN_CART", f"Dish '{dish_id}' is not in your cart.")
    cart.items.remove(existing)
    await _touch(s, cart)
    return cart


async def clear(s: AsyncSession, user_id: uuid.UUID) -> Cart:
    cart = await get_cart(s, user_id, lock=True)
    for it in list(cart.items):
        cart.items.remove(it)
    cart.budget_limit = None
    await _touch(s, cart)
    return cart
