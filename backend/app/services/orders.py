"""Confirmation lifecycle, atomic order placement, order lifecycle and simulator.

Confirmation lifecycle:
    preview_order -> PENDING --(human approval)--> APPROVED --place_order--> CONSUMED
    cart/profile change -> INVALIDATED ; now > expires_at -> EXPIRED
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock, safety
from app.config import get_settings
from app.errors import Conflict, DomainError, NotFound, SafetyViolation
from app.models import (Confirmation, ConfirmationStatus, Order, OrderStatus, OrderStatusHistory, Profile,
                        Restaurant)
from app.security import new_confirmation_id
from app.services import cart as cart_svc

# --------------------------------------------------------------------------- confirmations


def _snapshot(t: dict, cart_version: int) -> dict:
    return {"cart_version": cart_version,
            "restaurant_ids": [g["restaurant_id"] for g in t["groups"]],
            "delivery_fees": [g["delivery_fee"] for g in t["groups"]],
            "items": [{"dish_id": l["dish_id"], "quantity": l["quantity"], "unit_price": l["unit_price"],
                       **({"for": l["for_names"]} if l.get("for_names") else {})} for l in t["lines"]],
            "subtotal": t["subtotal"], "delivery_fee": t["delivery_fee"], "platform_fee": t["platform_fee"],
            "total": t["total"]}


def _hash(snap: dict) -> str:
    return hashlib.sha256(json.dumps(snap, sort_keys=True).encode()).hexdigest()


async def _validate_cart_for_order(s: AsyncSession, cart, profile: Profile, t: dict) -> list[dict]:
    v: list[dict] = []
    if not t["lines"]:
        v.append({"code": "CART_EMPTY", "message": "Your cart is empty."})
        return v
    v += [x.to_dict() for x in cart_svc.check_items(profile, cart)]
    for g in t["groups"]:
        if not g["is_open"]:
            v.append({"code": "RESTAURANT_CLOSED", "message": f"{g['name']} is not accepting orders right now."})
    v += [x.to_dict() for x in safety.check_cart_totals(t["total"], cart.budget_limit, cart.budget_override)]
    return v


async def preview_order(s: AsyncSession, user_id: uuid.UUID, profile: Profile) -> dict:
    st = get_settings()
    cart = await cart_svc.get_cart(s, user_id, lock=True)
    t = await cart_svc.totals(s, cart, profile)
    violations = await _validate_cart_for_order(s, cart, profile, t)
    if violations:
        raise SafetyViolation(violations[0]["code"], violations[0]["message"], {"violations": violations})
    # only one live confirmation per user
    await s.execute(update(Confirmation)
                    .where(Confirmation.user_id == user_id,
                           Confirmation.status.in_([ConfirmationStatus.PENDING, ConfirmationStatus.APPROVED]))
                    .values(status=ConfirmationStatus.INVALIDATED))
    snap = _snapshot(t, cart.version)
    now = clock.now()
    conf = Confirmation(id=new_confirmation_id(), user_id=user_id, cart_id=cart.id, cart_version=cart.version,
                        profile_version=profile.version, snapshot=snap, snapshot_hash=_hash(snap),
                        total=t["total"], requires_high_value_ack=t["total"] > st.high_value_threshold,
                        status=ConfirmationStatus.PENDING, created_at=now,
                        expires_at=now + timedelta(seconds=st.confirmation_ttl_seconds))
    s.add(conf)
    await s.flush()
    view = await cart_svc.cart_view(s, cart, profile)
    rest = t["restaurant"]
    return {
        "confirmation_id": conf.id, "user_id": str(user_id), "status": conf.status.value,
        "restaurant": {"restaurant_id": rest.id, "name": rest.name, "city": rest.city},
        "restaurants": t["groups"], "multi_restaurant": len(t["groups"]) > 1,
        "cart": view, "items": view["items"], "subtotal": t["subtotal"], "delivery_fee": t["delivery_fee"],
        "platform_fee": t["platform_fee"], "total": t["total"], "currency": "INR",
        "estimated_delivery_minutes": t["eta"].eta_minutes, "delivery_address": profile.address or profile.city,
        "expires_at": conf.expires_at.isoformat(), "expires_in_seconds": st.confirmation_ttl_seconds,
        "requires_high_value_ack": conf.requires_high_value_ack,
        "high_value_threshold": st.high_value_threshold,
        "next_step": ("Show this preview to the user and get explicit approval before calling place_order."
                      + (f" Total exceeds ₹{st.high_value_threshold}: also get a separate explicit "
                         f"acknowledgement of the amount and pass high_value_ack=true."
                         if conf.requires_high_value_ack else "")),
    }


async def _load_conf_for_user(s: AsyncSession, user_id: uuid.UUID, confirmation_id: str,
                              lock: bool = False) -> Confirmation:
    q = select(Confirmation).where(Confirmation.id == confirmation_id)
    if lock:
        q = q.with_for_update()
    conf = (await s.execute(q)).scalar_one_or_none()
    # same error for "missing" and "someone else's" -> no existence oracle
    if conf is None or conf.user_id != user_id:
        raise DomainError("INVALID_CONFIRMATION", "Confirmation ID is not valid for this user.", status=404)
    return conf


async def approve(s: AsyncSession, user_id: uuid.UUID, confirmation_id: str, via: str,
                  high_value_ack: bool = False) -> Confirmation:
    """Record a human approval. Called only by human-facing paths (web button, Genie's deterministic
    approval gate, MCP elicitation) - never exposed as an MCP tool."""
    conf = await _load_conf_for_user(s, user_id, confirmation_id, lock=True)
    _check_live(conf)
    now = clock.now()
    conf.status = ConfirmationStatus.APPROVED
    conf.approved_at = conf.approved_at or now
    conf.approved_via = via
    if high_value_ack:
        conf.high_value_acked_at = now
    await s.flush()
    return conf


def _check_live(conf: Confirmation) -> None:
    if conf.status == ConfirmationStatus.CONSUMED:
        raise Conflict("CONFIRMATION_ALREADY_USED", "This confirmation has already been used to place an order.")
    if conf.status == ConfirmationStatus.INVALIDATED:
        raise Conflict("CONFIRMATION_INVALIDATED", "The cart or profile changed after this preview. "
                                                   "Call preview_order again.")
    if conf.status == ConfirmationStatus.EXPIRED or conf.expires_at <= clock.now():
        raise Conflict("CONFIRMATION_EXPIRED", "This confirmation has expired. Call preview_order again.")


async def place_order(s: AsyncSession, user_id: uuid.UUID, profile_unused: Profile | None, confirmation_id: str,
                      *, high_value_ack: bool = False, require_approval: bool = False,
                      approved_now_via: str | None = None) -> dict:
    """Atomically validate and consume a confirmation, then create the order. All checks run inside one
    transaction holding row locks on the confirmation and the cart."""
    st = get_settings()
    conf = await _load_conf_for_user(s, user_id, confirmation_id, lock=True)
    if conf.status == ConfirmationStatus.CONSUMED:
        existing = (await s.execute(select(Order.id).where(Order.confirmation_id == conf.id))).scalar_one_or_none()
        raise Conflict("CONFIRMATION_ALREADY_USED", "This confirmation was already used; no new order was created.",
                       {"order_id": str(existing) if existing else None})
    if conf.status != ConfirmationStatus.EXPIRED and conf.expires_at <= clock.now() and \
            conf.status in (ConfirmationStatus.PENDING, ConfirmationStatus.APPROVED):
        conf.status = ConfirmationStatus.EXPIRED
        await s.commit()
        raise Conflict("CONFIRMATION_EXPIRED", "This confirmation has expired. Call preview_order again.")
    _check_live(conf)
    profile = await s.get(Profile, user_id, populate_existing=True)
    if profile.version != conf.profile_version:
        conf.status = ConfirmationStatus.INVALIDATED
        await s.commit()
        raise Conflict("CONFIRMATION_INVALIDATED", "Your profile changed after the preview. Preview again.")
    cart = await cart_svc.get_cart(s, user_id, lock=True)
    t = await cart_svc.totals(s, cart, profile)
    snap = _snapshot(t, cart.version)
    if cart.version != conf.cart_version or _hash(snap) != conf.snapshot_hash:
        conf.status = ConfirmationStatus.INVALIDATED
        await s.commit()
        raise Conflict("CONFIRMATION_INVALIDATED", "The cart changed after the preview. Preview again.")
    violations = await _validate_cart_for_order(s, cart, profile, t)
    if violations:
        raise SafetyViolation(violations[0]["code"], violations[0]["message"], {"violations": violations})
    if approved_now_via:
        conf.approved_at = conf.approved_at or clock.now()
        conf.approved_via = approved_now_via
    if require_approval and conf.approved_at is None:
        raise DomainError("APPROVAL_REQUIRED", "The user has not approved this order preview yet.", status=403)
    if conf.requires_high_value_ack:
        if not high_value_ack:
            raise DomainError("HIGH_VALUE_ACK_REQUIRED",
                              f"Order total ₹{conf.total} exceeds ₹{st.high_value_threshold}. Show the total and "
                              f"get a separate explicit confirmation, then retry with high_value_ack=true.",
                              {"total": conf.total}, status=403)
        if require_approval and conf.high_value_acked_at is None:
            raise DomainError("HIGH_VALUE_ACK_REQUIRED",
                              f"The user has not separately confirmed the ₹{conf.total} amount.",
                              {"total": conf.total}, status=403)
    now = clock.now()
    rest: Restaurant = t["restaurant"]
    order = Order(user_id=user_id, restaurant_id=rest.id, confirmation_id=conf.id, breakdown=t["groups"],
                  items=[{**{k: l[k] for k in ("dish_id", "name", "unit_price", "quantity", "line_total", "diet",
                                               "allergens", "spice_level", "restaurant_id", "restaurant_name")},
                          **({"for": l["for_names"]} if l.get("for_names") else {})} for l in t["lines"]],
                  subtotal=t["subtotal"], delivery_fee=t["delivery_fee"], platform_fee=t["platform_fee"],
                  total=t["total"], eta_minutes=t["eta"].eta_minutes, prep_minutes=t["eta"].prep_minutes,
                  delivery_address=profile.address or profile.city, status=OrderStatus.PLACED, placed_at=now)
    s.add(order)
    conf.status = ConfirmationStatus.CONSUMED
    conf.consumed_at = now
    try:
        await s.flush()
    except IntegrityError:
        await s.rollback()
        raise Conflict("CONFIRMATION_ALREADY_USED", "This confirmation was already used.")
    s.add(OrderStatusHistory(order_id=order.id, from_status=None, to_status=OrderStatus.PLACED.value, at=now,
                             reason="order placed"))
    for it in list(cart.items):
        cart.items.remove(it)
    cart.version += 1
    cart.restaurant_id = None
    cart.budget_override = False
    cart.extra_allergens, cart.diet_restriction = [], None
    cart.group_id = None
    await s.flush()
    await s.refresh(order, ["history"])
    return order_view(order, rest)


# --------------------------------------------------------------------------- lifecycle

ALLOWED = {
    OrderStatus.PLACED: {OrderStatus.ACCEPTED, OrderStatus.CANCELLED},
    OrderStatus.ACCEPTED: {OrderStatus.PREPARING, OrderStatus.CANCELLED},
    OrderStatus.PREPARING: {OrderStatus.OUT_FOR_DELIVERY},
    OrderStatus.OUT_FOR_DELIVERY: {OrderStatus.DELIVERED},
    OrderStatus.DELIVERED: set(),
    OrderStatus.CANCELLED: set(),
}
FLOW = [OrderStatus.PLACED, OrderStatus.ACCEPTED, OrderStatus.PREPARING, OrderStatus.OUT_FOR_DELIVERY,
        OrderStatus.DELIVERED]
CANCELLABLE = {OrderStatus.PLACED, OrderStatus.ACCEPTED}


def transition(order: Order, to: OrderStatus, at: datetime, reason: str) -> OrderStatusHistory:
    if to not in ALLOWED[order.status]:
        raise Conflict("INVALID_TRANSITION", f"Cannot move order from {order.status.value} to {to.value}.")
    h = OrderStatusHistory(order_id=order.id, from_status=order.status.value, to_status=to.value, at=at,
                           reason=reason)
    order.status = to
    order.history.append(h)
    return h


def schedule(order: Order) -> list[tuple[OrderStatus, datetime]]:
    """Deterministic simulated timeline: accepted after 1 min, preparing after 2 more, out for delivery when
    food is ready, delivered at the ETA. Divided by TWIGGY_SIM_SPEED."""
    k = 1.0 / max(get_settings().sim_speed, 0.001)
    p = order.placed_at
    accepted = p + timedelta(minutes=1 * k)
    preparing = accepted + timedelta(minutes=2 * k)
    out = max(preparing + timedelta(minutes=1 * k), p + timedelta(minutes=(order.prep_minutes + 3) * k))
    delivered = max(out + timedelta(minutes=1 * k), p + timedelta(minutes=order.eta_minutes * k))
    return [(OrderStatus.ACCEPTED, accepted), (OrderStatus.PREPARING, preparing),
            (OrderStatus.OUT_FOR_DELIVERY, out), (OrderStatus.DELIVERED, delivered)]


def advance(order: Order, now: datetime | None = None) -> int:
    """Apply every due transition in order (never skips a state). Returns number of transitions."""
    now = now or clock.now()
    n = 0
    for status, due in schedule(order):
        if order.status in (OrderStatus.CANCELLED, OrderStatus.DELIVERED):
            break
        if FLOW.index(status) <= FLOW.index(order.status):
            continue
        if due > now:
            break
        transition(order, status, due, "simulator")
        n += 1
    return n


def order_view(order: Order, rest: Restaurant | None = None) -> dict:
    rest = rest or order.restaurant
    sched = {s.value: d.isoformat() for s, d in schedule(order)}
    groups = order.breakdown or [{"restaurant_id": order.restaurant_id, "name": rest.name if rest else None,
                                  "subtotal": order.subtotal, "delivery_fee": order.delivery_fee,
                                  "eta_minutes": order.eta_minutes}]
    return {
        "order_id": str(order.id), "status": order.status.value,
        "restaurant": {"restaurant_id": order.restaurant_id, "name": rest.name if rest else None},
        "restaurants": [{k: g.get(k) for k in ("restaurant_id", "name", "subtotal", "delivery_fee", "eta_minutes")}
                        for g in groups],
        "items": order.items, "subtotal": order.subtotal, "delivery_fee": order.delivery_fee,
        "platform_fee": order.platform_fee, "total": order.total, "currency": "INR",
        "placed_at": order.placed_at.isoformat(), "eta_minutes": order.eta_minutes,
        "estimated_delivery_at": (order.placed_at + timedelta(
            minutes=order.eta_minutes / max(get_settings().sim_speed, 0.001))).isoformat(),
        "delivery_address": order.delivery_address,
        "cancellable": order.status in CANCELLABLE, "cancel_reason": order.cancel_reason,
        "status_history": [{"from": h.from_status, "to": h.to_status, "at": h.at.isoformat(), "reason": h.reason}
                           for h in order.history],
        "simulated_schedule": sched if order.status != OrderStatus.CANCELLED else {},
    }


async def get_order(s: AsyncSession, user_id: uuid.UUID, order_id: str | None, lock: bool = False) -> Order:
    if order_id:
        try:
            oid = uuid.UUID(str(order_id))
        except ValueError:
            raise NotFound("ORDER_NOT_FOUND", "Order not found.")
        q = select(Order).where(Order.id == oid, Order.user_id == user_id)
    else:
        q = select(Order).where(Order.user_id == user_id).order_by(Order.placed_at.desc()).limit(1)
    if lock:
        q = q.with_for_update(of=Order)
    order = (await s.execute(q)).unique().scalar_one_or_none()
    if not order:
        raise NotFound("ORDER_NOT_FOUND", "Order not found." if order_id else "You have no orders yet.")
    return order


async def track(s: AsyncSession, user_id: uuid.UUID, order_id: str | None) -> dict:
    order = await get_order(s, user_id, order_id, lock=True)
    advance(order)  # lazily catch up so tracking is correct even if the simulator ticker is off
    await s.flush()
    return order_view(order)


async def cancel(s: AsyncSession, user_id: uuid.UUID, order_id: str, reason: str | None) -> dict:
    order = await get_order(s, user_id, order_id, lock=True)
    advance(order)
    if order.status not in CANCELLABLE:
        raise Conflict("NOT_CANCELLABLE", f"Order is {order.status.value}; it can only be cancelled while PLACED "
                                          f"or ACCEPTED.", {"status": order.status.value})
    transition(order, OrderStatus.CANCELLED, clock.now(), (reason or "cancelled by user")[:200])
    order.cancel_reason = (reason or "cancelled by user")[:500]
    await s.flush()
    return order_view(order)


async def list_orders(s: AsyncSession, user_id: uuid.UUID, limit: int = 20) -> list[dict]:
    rows = (await s.execute(select(Order).where(Order.user_id == user_id).order_by(Order.placed_at.desc())
                            .limit(limit))).unique().scalars().all()
    out = []
    for o in rows:
        advance(o)
        out.append(order_view(o))
    await s.flush()
    return out


async def simulator_tick(s: AsyncSession) -> int:
    rows = (await s.execute(select(Order).where(Order.status.notin_([OrderStatus.DELIVERED, OrderStatus.CANCELLED]))
                            .with_for_update(skip_locked=True, of=Order))).unique().scalars().all()
    return sum(advance(o) for o in rows)
