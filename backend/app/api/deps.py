from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import Profile, User
from app.services import auth as auth_svc


@dataclass
class Principal:
    user: User
    profile: Profile
    token: str


def bearer(authorization: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


async def current(authorization: str | None = Header(default=None),
                  s: AsyncSession = Depends(get_session, scope="function")) -> Principal:
    token = bearer(authorization)
    user = await auth_svc.resolve_token(s, token)
    profile = await auth_svc.get_profile(s, user.id)
    return Principal(user, profile, token or "")
