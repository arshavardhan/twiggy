"""REST API used by the Genie web app (and the evaluation token endpoint)."""
from __future__ import annotations

import asyncio
import json
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, current
from app.api.schemas import (ApproveIn, DemoIn, CancelIn, CartItemIn, EvalTokenIn, GroupCreateIn, GroupItemIn, LoginIn,
                             PlaceIn, ProfileIn, SignupIn)
from app.config import get_settings
from app.db import get_session, session_scope
from app.errors import DomainError
from app.models import Confirmation
from app.services import auth as auth_svc
from app.services import cart as cart_svc
from app.security import hash_token
from app.services import catalog, orders

router = APIRouter(prefix="/api")


def profile_view(p) -> dict:
    return {"name": p.name, "address": p.address, "city": p.city, "latitude": p.latitude, "longitude": p.longitude,
            "diet": p.diet.value, "allergens": list(p.allergens or []), "default_budget": p.default_budget,
            "preferences": p.preferences, "version": p.version}


# ------------------------------------------------------------------ auth
@router.post("/auth/signup", status_code=201)
async def signup(body: SignupIn, request: Request, s: AsyncSession = Depends(get_session, scope="function")):
    _limit(request, "signup", get_settings().signup_rate_per_minute, "Too many sign-ups from here, try again in a minute.")
    user, token = await auth_svc.signup(s, body.email, body.password,
                                        body.model_dump(exclude={"email", "password"}))
    p = await auth_svc.get_profile(s, user.id)
    return {"token": token, "user": {"id": str(user.id), "email": user.email}, "profile": profile_view(p)}


@router.post("/auth/login")
async def login(body: LoginIn, request: Request, s: AsyncSession = Depends(get_session, scope="function")):
    st = get_settings()
    _limit(request, "login", st.login_ip_rate_per_minute, "Too many sign-in attempts, try again in a minute.")
    _limit(request, "login-email", st.login_rate_per_minute,
           "Too many sign-in attempts for this account, try again in a minute.", key=body.email.strip().lower())
    user, token = await auth_svc.login(s, body.email, body.password)
    p = await auth_svc.get_profile(s, user.id)
    return {"token": token, "user": {"id": str(user.id), "email": user.email}, "profile": profile_view(p)}


@router.post("/auth/demo")
async def demo_login(request: Request, body: DemoIn | None = None,
                     s: AsyncSession = Depends(get_session, scope="function")):
    """One-click sign-in to a public demo account (the ones listed in the README), so reviewers can try Genie
    without typing credentials. The demo accounts are created on first use if they don't exist yet."""
    from sqlalchemy import select as _select

    from app import seed_demo
    from app.models import User
    st = get_settings()
    _limit(request, "demo-login", st.signup_rate_per_minute, "Too many demo sign-ins, try again in a minute.")
    email = f"demo.{(body or DemoIn()).account}@twiggy.app"
    user = (await s.execute(_select(User).where(User.email == email))).unique().scalar_one_or_none()
    if user is None:
        await seed_demo.seed()
        user = (await s.execute(_select(User).where(User.email == email))).unique().scalar_one()
    token = await auth_svc.issue_token(s, user)
    p = await auth_svc.get_profile(s, user.id)
    return {"token": token, "user": {"id": str(user.id), "email": user.email}, "profile": profile_view(p)}


@router.post("/auth/logout")
async def logout(me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function")):
    await auth_svc.logout(s, me.token)
    return {"ok": True}


@router.get("/auth/me")
async def me_(me: Principal = Depends(current)):
    return {"user": {"id": str(me.user.id), "email": me.user.email}, "profile": profile_view(me.profile)}


@router.get("/profile")
async def get_profile(me: Principal = Depends(current)):
    return profile_view(me.profile)


@router.put("/profile")
async def put_profile(body: ProfileIn, me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function")):
    p = await auth_svc.update_profile(s, me.user.id, body.model_dump(exclude_unset=True))
    return profile_view(p)


@router.post("/auth/assistant-token")
async def assistant_token(request: Request, me: Principal = Depends(current),
                          s: AsyncSession = Depends(get_session, scope="function")):
    """A separate token for connecting an MCP client (Claude Desktop, Cursor, your own code) to this account.
    It acts as this user only, survives logging out of the web app, and expires after 30 days."""
    st = get_settings()
    _limit(request, "assistant-token", st.assistant_token_rate_per_minute, "Too many connection tokens requested.",
           key=str(me.user.id))
    from datetime import timedelta

    from app import clock
    token = await auth_svc.issue_token(s, me.user, hours=st.assistant_token_ttl_hours)
    expires = clock.now() + timedelta(hours=st.assistant_token_ttl_hours)
    return {"token": token, "expires_at": expires.isoformat(), "mcp_url": "/mcp"}


def _is_connection_token(t) -> bool:
    """Connection tokens live 30 days; web sessions 7 days and test tokens 24 h (no schema change needed)."""
    return t.created_at is not None and (t.expires_at - t.created_at).total_seconds() > 8 * 24 * 3600


@router.get("/auth/assistant-tokens")
async def list_assistant_tokens(me: Principal = Depends(current),
                                s: AsyncSession = Depends(get_session, scope="function")):
    """This user's active connection tokens (never the token values: only when they were made and expire)."""
    from sqlalchemy import select as _select

    from app import clock
    from app.models import AuthToken
    rows = (await s.execute(_select(AuthToken).where(AuthToken.user_id == me.user.id, AuthToken.revoked_at.is_(None),
                                                     AuthToken.expires_at > clock.now())
                            .order_by(AuthToken.created_at.desc()))).scalars().all()
    return {"tokens": [{"id": str(t.id), "created_at": t.created_at.isoformat(), "expires_at": t.expires_at.isoformat()}
                       for t in rows if _is_connection_token(t)]}


@router.delete("/auth/assistant-tokens/{token_id}")
async def revoke_assistant_token(token_id: str, me: Principal = Depends(current),
                                 s: AsyncSession = Depends(get_session, scope="function")):
    """Disconnect an assistant: revoke one of this user's connection tokens."""
    import uuid as _uuid

    from app import clock
    from app.models import AuthToken
    from app.services import auth as _auth
    try:
        tid = _uuid.UUID(token_id)
    except ValueError:
        raise DomainError("NOT_FOUND", "No such connection token.", status=404) from None
    t = await s.get(AuthToken, tid)
    if t is None or t.user_id != me.user.id or not _is_connection_token(t) or t.revoked_at is not None:
        raise DomainError("NOT_FOUND", "No such connection token.", status=404)
    t.revoked_at = clock.now()
    _auth._TOKEN_CACHE.pop(t.token_hash, None)
    return {"ok": True}


# ------------------------------------------------------------------ evaluation token (exact contract)
_rate: dict[str, deque] = defaultdict(deque)


@router.post("/eval/token")
async def eval_token(body: EvalTokenIn, request: Request, s: AsyncSession = Depends(get_session, scope="function")):
    st = get_settings()
    if not st.eval_token_enabled:
        raise DomainError("EVAL_DISABLED", "Evaluation tokens are disabled on this deployment.", status=404)
    _limit(request, "eval-token", st.eval_token_rate_per_minute, "Too many evaluation token requests.")
    token = await auth_svc.create_eval_user(s, body.diet, body.allergens, body.city, body.budget)
    return {"token": token}


# ------------------------------------------------------------------ catalog
@router.get("/restaurants")
async def search(me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function"),
                 city: str | None = None, cuisine: str | None = None, query: str | None = None,
                 max_budget: int | None = Query(None, ge=1), max_eta_minutes: int | None = Query(None, ge=5),
                 min_rating: float | None = Query(None, ge=0, le=5), open_only: bool = True,
                 limit: int = Query(10, ge=1, le=50)):
    return await catalog.search_restaurants(s, me.profile, city=city, cuisine=cuisine, query=query,
                                            max_budget=max_budget, max_eta_minutes=max_eta_minutes,
                                            min_rating=min_rating, open_only=open_only, limit=limit)


@router.get("/restaurants/{restaurant_id}/menu")
async def menu(restaurant_id: str, me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function"),
               eligible_only: bool = False):
    return await catalog.get_menu(s, me.profile, restaurant_id, eligible_only=eligible_only)


@router.get("/suggestions")
async def suggestions(me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function"),
                      limit: int = Query(6, ge=1, le=12), max_price: int | None = Query(None, ge=1)):
    """Dishes for the current time of day and local weather, filtered by the user's diet and allergens."""
    from app.services import context
    return await context.suggest(s, me.profile, limit=limit, max_price=max_price)


# ------------------------------------------------------------------ cart
@router.get("/cart")
async def get_cart(me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function")):
    return await cart_svc.cart_view(s, await cart_svc.get_cart(s, me.user.id), me.profile)


@router.post("/cart/items")
async def add_item(body: CartItemIn, me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function")):
    cart = await cart_svc.add_item(s, me.user.id, me.profile, body.dish_id, body.quantity, body.mode, body.budget,
                                   body.allow_over_budget, body.replace_cart, body.diet, body.exclude_allergens)
    return await cart_svc.cart_view(s, cart, me.profile)


@router.delete("/cart/items/{dish_id}")
async def remove_item(dish_id: str, me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function")):
    cart = await cart_svc.remove_item(s, me.user.id, dish_id)
    return await cart_svc.cart_view(s, cart, me.profile)


@router.delete("/cart")
async def clear_cart(me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function")):
    cart = await cart_svc.clear(s, me.user.id)
    return await cart_svc.cart_view(s, cart, me.profile)


# ------------------------------------------------------------------ confirmation & orders
@router.post("/orders/preview")
async def preview(me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function")):
    return await orders.preview_order(s, me.user.id, me.profile)


@router.get("/confirmations/{confirmation_id}")
async def get_confirmation(confirmation_id: str, me: Principal = Depends(current),
                           s: AsyncSession = Depends(get_session, scope="function")):
    conf = await s.get(Confirmation, confirmation_id)
    if not conf or conf.user_id != me.user.id:
        raise DomainError("INVALID_CONFIRMATION", "Confirmation ID is not valid for this user.", status=404)
    return {"confirmation_id": conf.id, "status": conf.status.value, "total": conf.total,
            "snapshot": conf.snapshot, "requires_high_value_ack": conf.requires_high_value_ack,
            "approved_at": conf.approved_at and conf.approved_at.isoformat(),
            "expires_at": conf.expires_at.isoformat()}


@router.post("/confirmations/{confirmation_id}/approve")
async def approve(confirmation_id: str, body: ApproveIn, me: Principal = Depends(current),
                  s: AsyncSession = Depends(get_session, scope="function")):
    """Human approval from the web UI (button click). Never exposed as an MCP tool."""
    conf = await orders.approve(s, me.user.id, confirmation_id, via="web_button", high_value_ack=body.high_value_ack)
    return {"confirmation_id": conf.id, "status": conf.status.value}


@router.post("/orders", status_code=201)
async def place(body: PlaceIn, me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function")):
    """Web checkout: clicking 'Place order' is the explicit approval."""
    return await orders.place_order(s, me.user.id, me.profile, body.confirmation_id,
                                    high_value_ack=body.high_value_ack, approved_now_via="web_button")


@router.get("/orders")
async def list_orders(me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function")):
    return {"orders": await orders.list_orders(s, me.user.id)}


@router.get("/orders/{order_id}")
async def get_order(order_id: str, me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function")):
    return await orders.track(s, me.user.id, order_id)


@router.post("/orders/{order_id}/cancel")
async def cancel(order_id: str, body: CancelIn, me: Principal = Depends(current),
                 s: AsyncSession = Depends(get_session, scope="function")):
    return await orders.cancel(s, me.user.id, order_id, body.reason)


@router.get("/orders/{order_id}/events")
async def order_events(order_id: str, me: Principal = Depends(current)):
    """Server-Sent Events: emits the order whenever its status changes, until it is final."""
    user_id = me.user.id

    async def gen():
        last = None
        # serverless functions have a hard duration limit (300 s on Vercel Hobby): end the stream at 4 min and
        # let the client reconnect; locally keep it open up to an hour
        for _ in range(240 if get_settings().on_vercel else 3600):
            async with session_scope() as s:
                view = await orders.track(s, user_id, order_id)
            key = (view["status"], len(view["status_history"]))
            if key != last:
                last = key
                yield f"event: order\ndata: {json.dumps(view)}\n\n"
            else:
                yield ": keep-alive\n\n"
            if view["status"] in ("DELIVERED", "CANCELLED"):
                return
            await asyncio.sleep(1.0)
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------ group orders
async def _optional_viewer(s: AsyncSession, authorization: str | None):
    from app.api.deps import bearer
    tok = bearer(authorization)
    if not tok:
        return None, None
    try:
        user = await auth_svc.resolve_token(s, tok)
        return user, await auth_svc.get_profile(s, user.id)
    except DomainError:
        return None, None


def _client_ip(request: Request) -> str:
    """The visitor's IP. On Vercel the app sits behind Vercel's proxy, which sets x-real-ip / x-forwarded-for
    itself (clients can't spoof them there); elsewhere the socket address is used."""
    if get_settings().on_vercel:
        fwd = request.headers.get("x-real-ip") or (request.headers.get("x-forwarded-for") or "").split(",")[0]
        if fwd.strip():
            return fwd.strip()
    return request.client.host if request.client else "?"


def _limit(request: Request, bucket: str, per_minute: int, message: str = "Too many requests, slow down a little.",
           key: str | None = None) -> None:
    """Sliding one-minute window, in memory (per server instance; a baseline, not a distributed limiter)."""
    q, now = _rate[f"{bucket}:{key or _client_ip(request)}"], time.monotonic()
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= per_minute:
        raise DomainError("RATE_LIMITED", message, status=429)
    q.append(now)


async def _group_payload(s: AsyncSession, g, viewer_user=None, tokens: str | None = None) -> dict:
    from app.services import groups
    host = await auth_svc.get_profile(s, g.host_user_id)
    toks = {hash_token(t) for t in (tokens or "").split(",") if t}
    return groups.group_view(g, host.name, toks, is_host=bool(viewer_user and viewer_user.id == g.host_user_id))


@router.post("/groups", status_code=201)
async def create_group(body: GroupCreateIn, me: Principal = Depends(current),
                       s: AsyncSession = Depends(get_session, scope="function")):
    from app.services import groups
    g = await groups.create(s, me.user.id, body.restaurant_id, body.title)
    return await _group_payload(s, g, me.user)


@router.get("/groups")
async def my_groups(me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function")):
    from app.services import groups
    return {"groups": [await _group_payload(s, g, me.user) for g in await groups.host_groups(s, me.user.id)]}


@router.get("/groups/{code}")
async def get_group(code: str, request: Request, authorization: str | None = Header(default=None),
                    x_group_tokens: str | None = Header(default=None),
                    s: AsyncSession = Depends(get_session, scope="function")):
    """Public: anyone with the link can view the shared cart."""
    from app.services import groups
    _limit(request, "group-read", 240)
    user, _ = await _optional_viewer(s, authorization)
    return await _group_payload(s, await groups.get_group(s, code), user, x_group_tokens)


@router.get("/groups/{code}/menu")
async def group_menu(code: str, request: Request, diet: str = Query("veg"), allergens: str = Query(""),
                     authorization: str | None = Header(default=None),
                     s: AsyncSession = Depends(get_session, scope="function")):
    """Public: the restaurant's menu with eligibility for the viewer's declared diet/allergens."""
    from app.services import groups
    _limit(request, "group-read", 240)
    g = await groups.get_group(s, code)
    _, viewer = await _optional_viewer(s, authorization)
    try:
        return await groups.menu_for(s, g, diet, [a for a in allergens.split(",") if a.strip()], viewer)
    except ValueError as e:
        raise DomainError("INVALID_DIET", str(e))


@router.post("/groups/{code}/items", status_code=201)
async def add_group_item(code: str, body: GroupItemIn, request: Request,
                         authorization: str | None = Header(default=None),
                         s: AsyncSession = Depends(get_session, scope="function")):
    """Public: add an item for yourself. Returns an edit_token so you (only) can remove it later."""
    from app.services import groups
    _limit(request, "group-write", 30)
    user, viewer = await _optional_viewer(s, authorization)
    it, token = await groups.add_item(s, code, body.name, body.diet, body.allergens, body.dish_id, body.quantity,
                                      user.id if user else None, viewer)
    g = await groups.get_group(s, code)
    return {"item_id": it.id, "edit_token": token, "group": await _group_payload(s, g, user, token)}


@router.delete("/groups/{code}/items/{item_id}")
async def remove_group_item(code: str, item_id: int, request: Request,
                            authorization: str | None = Header(default=None),
                            x_group_token: str | None = Header(default=None),
                            s: AsyncSession = Depends(get_session, scope="function")):
    from app.services import groups
    _limit(request, "group-write", 30)
    user, _ = await _optional_viewer(s, authorization)
    g = await groups.remove_item(s, code, item_id, x_group_token, user.id if user else None)
    return await _group_payload(s, g, user, x_group_token)


@router.post("/groups/{code}/checkout")
async def checkout_group(code: str, me: Principal = Depends(current),
                         s: AsyncSession = Depends(get_session, scope="function")):
    """Host only: lock the group and move items into the host's cart. Then preview + approve as usual."""
    from app.services import groups
    cart = await groups.checkout(s, code, me.user.id, me.profile)
    return await cart_svc.cart_view(s, cart, me.profile)


@router.post("/groups/{code}/cancel")
async def cancel_group(code: str, me: Principal = Depends(current),
                       s: AsyncSession = Depends(get_session, scope="function")):
    from app.services import groups
    g = await groups.cancel(s, code, me.user.id)
    return await _group_payload(s, g, me.user)


@router.get("/health")
async def health(s: AsyncSession = Depends(get_session, scope="function")):

    from app import clock
    from app.agent.llm import provider_info
    from app.mcp_server import AUDIT_FAILURES
    from app.services.catalog import catalogue_status
    cat = await catalogue_status(s)
    return {"ok": True, "restaurants": cat["restaurants"], "dishes": cat["dishes"], "catalogue": cat,
            "llm": provider_info(), "server_time": clock.now().isoformat(), "audit_failures": AUDIT_FAILURES}
