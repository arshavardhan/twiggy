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


def _loop_id() -> int | None:
    import asyncio
    try:
        return id(asyncio.get_running_loop())
    except RuntimeError:
        return None


_engine_loop: int | None = None
_loop_changed = False


def engine() -> AsyncEngine:
    """The shared engine. On Vercel a small pool is kept so a warm function reuses its Neon connections
    (a new connection costs a TLS handshake, login and type lookup: several round trips). asyncpg
    connections belong to the event loop that opened them, so if the runtime ever switches loops the
    engine is rebuilt and pooling is switched off for the rest of the process (NullPool)."""
    global _engine, _sessionmaker, _engine_loop, _loop_changed
    st = get_settings()
    loop = _loop_id()
    if _engine is not None and st.on_vercel and loop is not None and _engine_loop not in (None, loop):
        _engine = None                      # the old loop is gone; its connections can't be reused
        _loop_changed = True
    if _engine is None:
        url, connect_args = normalize_url(st.database_url)
        if st.on_vercel and _loop_changed:
            from sqlalchemy.pool import NullPool
            _engine = create_async_engine(url, poolclass=NullPool, connect_args=connect_args)
        elif st.on_vercel:
            # no pre-ping: it costs a BEGIN/ping/ROLLBACK round trip on every checkout. Connections are
            # recycled after 2 minutes instead, well before idle network timeouts drop them.
            _engine = create_async_engine(url, pool_recycle=120, connect_args=connect_args,
                                          pool_size=3, max_overflow=7)
        else:
            _engine = create_async_engine(url, pool_pre_ping=True, connect_args=connect_args,
                                          pool_size=10, max_overflow=20)
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
        _engine_loop = loop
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
