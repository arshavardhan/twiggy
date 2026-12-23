from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class Base(DeclarativeBase):
    pass


_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def normalize_url(url: str) -> tuple[str, dict]:
    """Accept the URLs Postgres providers hand out (postgres://, postgresql://, ?sslmode=require,
    Neon/PgBouncer pooled hosts) and return (sqlalchemy asyncpg url, connect_args)."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    parts = urlsplit(url)
    scheme = "postgresql+asyncpg" if parts.scheme in ("postgres", "postgresql", "postgresql+asyncpg") else parts.scheme
    q = dict(parse_qsl(parts.query))
    connect_args: dict = {}
    ssl = q.pop("sslmode", None) or q.pop("ssl", None)
    q.pop("channel_binding", None)            # libpq-only option, unknown to asyncpg
    if ssl and ssl not in ("disable", "allow", "prefer"):
        connect_args["ssl"] = True
    if "pooler" in (parts.hostname or "") or q.pop("pgbouncer", None):
        # transaction-mode poolers can't keep prepared statements between queries
        connect_args["statement_cache_size"] = 0
        connect_args["prepared_statement_name_func"] = lambda: f"__tg_{uuid.uuid4().hex}__"
    return urlunsplit((scheme, parts.netloc, parts.path, urlencode(q), parts.fragment)), connect_args


def engine() -> AsyncEngine:
    global _engine, _sessionmaker
    if _engine is None:
        st = get_settings()
        url, connect_args = normalize_url(st.database_url)
        sizes = {"pool_size": 3, "max_overflow": 5} if st.on_vercel else {"pool_size": 10, "max_overflow": 20}
        _engine = create_async_engine(url, pool_pre_ping=True, connect_args=connect_args, **sizes)
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def sessionmaker() -> async_sessionmaker[AsyncSession]:
    engine()
    assert _sessionmaker is not None
    return _sessionmaker


async def reset_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """Transactional scope: commit on success, rollback on error."""
    async with sessionmaker()() as s:
        try:
            yield s
            await s.commit()
        except BaseException:
            await s.rollback()
            raise


async def get_session() -> AsyncIterator[AsyncSession]:
    async with session_scope() as s:
        yield s
