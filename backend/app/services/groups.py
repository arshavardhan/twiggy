"""Group orders: friends add items from a shared link; the host checks out into the normal (secure) flow.

Safety model
- Every item is validated against the restrictions of the person who added it (declared diet/allergens, made
  stricter by their saved profile when they are signed in) on add, again at checkout, and again by
  preview_order/place_order through per-item restrictions on the cart lines.
- The link code is unguessable (secrets), expires, and locks at checkout. Friends can only remove their own
  items (edit token); the host can remove any.
- Checkout moves items into the host's cart; the host then goes through preview -> single-use confirmation ->
  explicit approval exactly like any other order (₹2,000 rule included).
"""
from __future__ import annotations

import secrets
import uuid
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock, safety
from app.config import get_settings
from app.errors import Conflict, DomainError, NotFound, SafetyViolation, Unauthorized
from app.models import (Cart, CartItem, Confirmation, ConfirmationStatus, Diet, Dish, GroupItem, GroupOrder,
                        GroupStatus, Profile, Restaurant)
from app.security import hash_token
from app.services import catalog
from app.services import cart as cart_svc

GROUP_TTL_HOURS = 3
MAX_GROUP_ITEMS = 50
MAX_ITEM_QTY = 10
DIET_RANK = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}


def share_url(code: str) -> str:
    return f"{get_settings().frontend_url.rstrip('/')}/group/{code}"


def _is_open_group(g: GroupOrder) -> bool:
    return g.status == GroupStatus.OPEN and g.expires_at > clock.now()


async def get_group(s: AsyncSession, code: str, lock: bool = False) -> GroupOrder:
    q = select(GroupOrder).where(GroupOrder.code == code)
    if lock:
        q = q.with_for_update(of=GroupOrder)
    g = (await s.execute(q)).unique().scalar_one_or_none()
    if not g:
        raise NotFound("GROUP_NOT_FOUND", "This group order link is not valid.")
    return g


async def create(s: AsyncSession, host_id: uuid.UUID, restaurant_id: str, title: str | None) -> GroupOrder:
    rest = await catalog.get_restaurant(s, restaurant_id)
    if not safety.is_open(rest.opening_hours, rest.accepting_orders, clock.now()):
        raise SafetyViolation("RESTAURANT_CLOSED", f"{rest.name} is not accepting orders right now.")
    now = clock.now()
    g = GroupOrder(code=secrets.token_urlsafe(12), host_user_id=host_id, restaurant_id=rest.id,
                   title=(title or f"Group order from {rest.name}")[:120], status=GroupStatus.OPEN,
                   created_at=now, expires_at=now + timedelta(hours=GROUP_TTL_HOURS), items=[])
    g.restaurant = rest
    s.add(g)
    await s.flush()
    return g


def group_view(g: GroupOrder, host_name: str = "", viewer_tokens: set[str] | None = None,
               is_host: bool = False) -> dict:
    by_person: dict[str, list] = defaultdict(list)
    for it in g.items:
        by_person[it.participant_name].append(it)
    subtotal = sum(it.dish.price * it.quantity for it in g.items)
    rest = g.restaurant
    return {
        "code": g.code, "title": g.title, "status": g.status.value, "is_open": _is_open_group(g),
        "expires_at": g.expires_at.isoformat(), "host_name": host_name or "Host", "is_host": is_host,
        "share_url": share_url(g.code),
        "restaurant": {"restaurant_id": rest.id, "name": rest.name, "city": rest.city, "cuisines": rest.cuisines,
                       "is_open": safety.is_open(rest.opening_hours, rest.accepting_orders, clock.now())},
        "items": [{"item_id": it.id, "participant_name": it.participant_name, "dish_id": it.dish_id,
                   "name": it.dish.name, "unit_price": it.dish.price, "quantity": it.quantity,
                   "line_total": it.dish.price * it.quantity, "diet": it.diet, "allergens": it.allergens,
                   "mine": bool(viewer_tokens and it.edit_token_hash in viewer_tokens) or is_host}
                  for it in g.items],
        "participants": [{"name": n, "item_count": sum(i.quantity for i in its)} for n, its in by_person.items()],
        "item_count": sum(it.quantity for it in g.items), "subtotal": subtotal,
    }


def participant_restrictions(diet: str, allergens: list[str], profile: Profile | None) -> tuple[str, list[str]]:
    d = safety.normalize_diet(diet)
    a = set(safety.normalize_allergens(allergens))
    if profile is not None:                       # signed-in friend: their saved rules apply too (stricter only)
        pd = profile.diet.value
        d = d if DIET_RANK[d] >= DIET_RANK[pd] else pd
        a |= set(profile.allergens or [])
    return d, sorted(a)


async def menu_for(s: AsyncSession, g: GroupOrder, diet: str, allergens: list[str], viewer: Profile | None) -> dict:
    d, a = participant_restrictions(diet, allergens, viewer)
    host = await s.get(Profile, g.host_user_id)
    # delivery location is the host's; eligibility is the participant's
    pseudo = Profile(user_id=host.user_id, city=host.city, latitude=host.latitude, longitude=host.longitude,
                     diet=Diet(d), allergens=a, default_budget=host.default_budget)
    m = await catalog.get_menu(s, pseudo, g.restaurant_id)
    s.expunge(pseudo) if pseudo in s else None
    return m


async def add_item(s: AsyncSession, code: str, name: str, diet: str, allergens: list[str], dish_id: str,
                   quantity: int, viewer_user_id: uuid.UUID | None, viewer: Profile | None) -> tuple[GroupItem, str]:
    g = await get_group(s, code, lock=True)
    if not _is_open_group(g):
        raise Conflict("GROUP_CLOSED", "This group order is no longer accepting items.")
    if not 1 <= quantity <= MAX_ITEM_QTY:
        raise DomainError("INVALID_QUANTITY", f"Quantity must be between 1 and {MAX_ITEM_QTY}.")
    if sum(i.quantity for i in g.items) + quantity > MAX_GROUP_ITEMS:
        raise DomainError("GROUP_FULL", f"A group order can hold at most {MAX_GROUP_ITEMS} items.")
    # commas separate owners in an order line's "for" text, so they can't appear inside a name
    clean_name = " ".join((name or "").replace(",", " ").split())[:40]
    if len(clean_name) < 1:
        raise DomainError("NAME_REQUIRED", "Please enter your name.")
    dish = await s.get(Dish, dish_id)
    if not dish or dish.restaurant_id != g.restaurant_id:
        raise NotFound("DISH_NOT_FOUND", "That dish is not on this restaurant's menu.")
    rest = await s.get(Restaurant, g.restaurant_id)
    if not safety.is_open(rest.opening_hours, rest.accepting_orders, clock.now()):
        raise SafetyViolation("RESTAURANT_CLOSED", f"{rest.name} is not accepting orders right now.")
    d, a = participant_restrictions(diet, allergens, viewer)
    v = safety.check_dish(dish, d, a)
    if v:
        raise SafetyViolation(v[0].code, v[0].message, {"violations": [x.to_dict() for x in v]})
    token = secrets.token_urlsafe(16)
    it = GroupItem(group_id=g.id, participant_name=clean_name, participant_user_id=viewer_user_id,
                   edit_token_hash=hash_token(token), diet=d, allergens=a, dish_id=dish.id, quantity=quantity,
                   added_at=clock.now())
    it.dish = dish
    g.items.append(it)
    await s.flush()
    return it, token


async def remove_item(s: AsyncSession, code: str, item_id: int, edit_token: str | None,
                      host_id: uuid.UUID | None) -> GroupOrder:
    g = await get_group(s, code, lock=True)
    if not _is_open_group(g):
        raise Conflict("GROUP_CLOSED", "This group order is locked.")
    it = next((i for i in g.items if i.id == item_id), None)
    if not it:
        raise NotFound("ITEM_NOT_FOUND", "Item not found in this group order.")
    is_host = host_id is not None and host_id == g.host_user_id
    if not is_host and (not edit_token or hash_token(edit_token) != it.edit_token_hash):
        raise Unauthorized("NOT_YOUR_ITEM", "You can only remove items you added.")
    g.items.remove(it)
    await s.flush()
    return g


async def checkout(s: AsyncSession, code: str, host_id: uuid.UUID, host: Profile) -> Cart:
    """Lock the group and move its items into the host's cart, each line keeping its owners' restrictions.
    The host then previews and approves as for any order."""
    g = await get_group(s, code, lock=True)
    if g.host_user_id != host_id:
        raise NotFound("GROUP_NOT_FOUND", "Only the host can check out this group order.")
    if g.status == GroupStatus.CHECKED_OUT:
        raise Conflict("GROUP_ALREADY_CHECKED_OUT", "This group order was already checked out.")
    if not _is_open_group(g):
        raise Conflict("GROUP_CLOSED", "This group order has expired or was cancelled.")
    if not g.items:
        raise DomainError("GROUP_EMPTY", "Nobody has added anything yet.")
    rest = await s.get(Restaurant, g.restaurant_id)
    if not safety.is_open(rest.opening_hours, rest.accepting_orders, clock.now()):
        raise SafetyViolation("RESTAURANT_CLOSED", f"{rest.name} is not accepting orders right now.")
    # merge identical dishes; a merged line must be safe for EVERY friend who ordered it (strictest rules)
    lines: dict[str, dict] = {}
    for it in g.items:
        v = safety.check_dish(it.dish, it.diet, it.allergens)
        if v:
            raise SafetyViolation(v[0].code, f"{it.participant_name}: {v[0].message}",
                                  {"violations": [x.to_dict() for x in v]})
        ln = lines.setdefault(it.dish_id, {"dish": it.dish, "qty": 0, "names": [], "diet": "nonveg", "allergens": set()})
        ln["qty"] += it.quantity
        if it.participant_name not in ln["names"]:
            ln["names"].append(it.participant_name)
        ln["diet"] = ln["diet"] if DIET_RANK[ln["diet"]] >= DIET_RANK[it.diet] else it.diet
        ln["allergens"] |= set(it.allergens or [])
    cart = await cart_svc.get_cart(s, host_id, lock=True)
    for ci in list(cart.items):
        cart.items.remove(ci)
    await s.flush()
    for dish_id, ln in lines.items():
        if ln["qty"] > get_settings().max_item_quantity:
            raise DomainError("INVALID_QUANTITY", f"At most {get_settings().max_item_quantity} of one dish per order.")
        ci = CartItem(cart_id=cart.id, dish_id=dish_id, quantity=ln["qty"], added_at=clock.now(),
                      for_names=", ".join(ln["names"])[:200], for_diet=ln["diet"], for_allergens=sorted(ln["allergens"]))
        ci.dish = ln["dish"]
        cart.items.append(ci)
    cart.restaurant_id = g.restaurant_id
    cart.group_id = g.id
    cart.extra_allergens, cart.diet_restriction = [], None
    cart.budget_limit = None           # the host explicitly checks out the group total; ₹2,000 rule still applies
    cart.budget_override = True
    cart.version += 1
    await s.execute(update(Confirmation).where(Confirmation.user_id == host_id, Confirmation.status.in_(
        [ConfirmationStatus.PENDING, ConfirmationStatus.APPROVED])).values(status=ConfirmationStatus.INVALIDATED))
    g.status = GroupStatus.CHECKED_OUT
    g.checked_out_at = clock.now()
    await s.flush()
    return cart


async def cancel(s: AsyncSession, code: str, host_id: uuid.UUID) -> GroupOrder:
    g = await get_group(s, code, lock=True)
    if g.host_user_id != host_id:
        raise NotFound("GROUP_NOT_FOUND", "Only the host can cancel this group order.")
    if g.status != GroupStatus.OPEN:
        raise Conflict("GROUP_CLOSED", f"This group order is {g.status.value}.")
    g.status = GroupStatus.CANCELLED
    await s.flush()
    return g


async def host_groups(s: AsyncSession, host_id: uuid.UUID) -> list[GroupOrder]:
    return list((await s.execute(select(GroupOrder).where(GroupOrder.host_user_id == host_id)
                                 .order_by(GroupOrder.created_at.desc()).limit(20))).unique().scalars())
