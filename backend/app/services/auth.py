from __future__ import annotations

import secrets
import time
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock
from app.config import get_settings
from app.errors import Conflict, DomainError, Unauthorized
from app.models import AuthToken, Confirmation, ConfirmationStatus, Diet, Profile, User
from app.safety import normalize_allergens, normalize_diet
from app.security import hash_password, hash_token, new_token, verify_password


async def issue_token(s: AsyncSession, user: User, hours: int | None = None) -> str:
    token = new_token()
    ttl = hours or get_settings().token_ttl_hours
    s.add(AuthToken(user_id=user.id, token_hash=hash_token(token), expires_at=clock.now() + timedelta(hours=ttl)))
    await s.flush()
    return token


def _profile_fields(data: dict) -> dict:
    out = {}
    if "diet" in data and data["diet"] is not None:
        out["diet"] = Diet(normalize_diet(data["diet"]))
    if "allergens" in data and data["allergens"] is not None:
        out["allergens"] = normalize_allergens(data["allergens"])
    for k in ("name", "address", "city", "latitude", "longitude", "default_budget", "preferences"):
        if k in data and data[k] is not None:
            out[k] = data[k]
    return out


async def signup(s: AsyncSession, email: str, password: str, profile: dict) -> tuple[User, str]:
    email = email.strip().lower()
    if (await s.execute(select(User).where(User.email == email))).scalar_one_or_none():
        raise Conflict("EMAIL_TAKEN", "An account with this email already exists.")
    user = User(email=email, password_hash=hash_password(password))
    s.add(user)
    await s.flush()
    fields = _profile_fields(profile)
    s.add(Profile(user_id=user.id, **{"city": "Hyderabad", "diet": Diet.veg, "default_budget": 500, **fields}))
    await s.flush()
    return user, await issue_token(s, user)


async def login(s: AsyncSession, email: str, password: str) -> tuple[User, str]:
    user = (await s.execute(select(User).where(User.email == email.strip().lower()))).unique().scalar_one_or_none()
    if not user or not verify_password(password, user.password_hash):
        raise Unauthorized("INVALID_CREDENTIALS", "Email or password is incorrect.")
    return user, await issue_token(s, user)


# token_hash -> (user_id, token expiry, cached_at). One chat turn checks the same token several times (REST
# call, MCP initialize, each tool call); on a remote database every lookup is a round trip. Entries live 30 s
# and logout evicts them, so a revoked token stops working here at once (other instances: within 30 s).
_TOKEN_CACHE: dict[str, tuple[uuid.UUID, Any, float]] = {}
_TOKEN_TTL_S = 30.0


async def logout(s: AsyncSession, token: str) -> None:
    _TOKEN_CACHE.pop(hash_token(token), None)
    await s.execute(update(AuthToken).where(AuthToken.token_hash == hash_token(token))
                    .values(revoked_at=clock.now()))


def token_recently_verified(token: str | None) -> bool:
    """True if this token was checked against the database in the last few seconds and is unexpired, so a
    gate that only needs 'is this token valid?' (the /mcp door) can skip the database. Tools still load the
    user themselves."""
    if not token:
        return False
    hit = _TOKEN_CACHE.get(hash_token(token))
    return bool(hit and time.monotonic() - hit[2] < _TOKEN_TTL_S and hit[1] > clock.now())


async def resolve_token(s: AsyncSession, token: str | None) -> User:
    if not token:
        raise Unauthorized("AUTH_REQUIRED", "Missing bearer token.")
    h = hash_token(token)
    hit = _TOKEN_CACHE.get(h)
    if hit and time.monotonic() - hit[2] < _TOKEN_TTL_S and hit[1] > clock.now():
        user_id = hit[0]
    else:
        row = (await s.execute(select(AuthToken).where(AuthToken.token_hash == h))).scalar_one_or_none()
        if not row or row.revoked_at is not None or row.expires_at <= clock.now():
            _TOKEN_CACHE.pop(h, None)
            raise Unauthorized("INVALID_TOKEN", "Token is invalid, expired or revoked.")
        user_id = row.user_id
        if len(_TOKEN_CACHE) > 5000:
            _TOKEN_CACHE.clear()
        _TOKEN_CACHE[h] = (user_id, row.expires_at, time.monotonic())
    user = await s.get(User, user_id)
    if not user:
        raise Unauthorized("INVALID_TOKEN", "Token user no longer exists.")
    return user


async def create_eval_user(s: AsyncSession, diet: str, allergens: list[str], city: str, budget: int | None) -> str:
    user = User(email=f"eval-{uuid.uuid4().hex}@eval.twiggy.local", password_hash=None, is_eval=True)
    s.add(user)
    await s.flush()
    s.add(Profile(user_id=user.id, name="Eval User", address=f"{city} (city centre)", city=city,
                  diet=Diet(normalize_diet(diet)), allergens=normalize_allergens(allergens),
                  default_budget=budget))
    await s.flush()
    return await issue_token(s, user, hours=get_settings().eval_token_ttl_hours)


async def get_profile(s: AsyncSession, user_id: uuid.UUID) -> Profile:
    p = await s.get(Profile, user_id)
    if not p:
        raise DomainError("PROFILE_MISSING", "Profile not found.", status=404)
    return p


async def update_profile(s: AsyncSession, user_id: uuid.UUID, data: dict) -> Profile:
    p = await get_profile(s, user_id)
    fields = _profile_fields(data)
    changed = False
    for k, v in fields.items():
        if getattr(p, k) != v:
            setattr(p, k, v)
            changed = True
    if changed:
        p.version += 1
        # safety-relevant profile change -> outstanding confirmations are stale (brief F15)
        await s.execute(update(Confirmation)
                        .where(Confirmation.user_id == user_id,
                               Confirmation.status.in_([ConfirmationStatus.PENDING, ConfirmationStatus.APPROVED]))
                        .values(status=ConfirmationStatus.INVALIDATED))
    await s.flush()
    return p


def random_password() -> str:
    return secrets.token_urlsafe(16)
