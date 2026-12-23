"""Error responses the web app shows: readable validation messages, JSON 500s, Vercel-safe DB engine."""
import asyncio

from fastapi.testclient import TestClient

from app import db
from app.config import get_settings


def test_signup_budget_too_high_names_the_field(http):
    r = http.post("/api/auth/signup", json={"email": "big.budget@example.com", "password": "longenough1",
                                            "city": "Hyderabad", "diet": "veg", "default_budget": 500000})
    assert r.status_code == 422
    msg = r.json()["error"]["message"]
    assert msg.startswith("Default budget:") and "at most 100000" in msg


def test_unexpected_error_is_json(monkeypatch):
    from app.main import app
    from app.api import routes

    async def boom(*_a, **_k):
        raise RuntimeError("kaboom")
    monkeypatch.setattr(routes.auth_svc, "login", boom)
    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.post("/api/auth/login", json={"email": "x@example.com", "password": "whatever1"})
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "INTERNAL_ERROR" and "kaboom" not in r.text


def test_engine_survives_a_new_event_loop_on_vercel(monkeypatch):
    """Vercel may serve requests on different event loops; DB access must keep working."""
    from sqlalchemy import text
    st = get_settings()
    monkeypatch.setattr(st, "on_vercel", True)
    saved = (db._engine, db._sessionmaker, db._engine_loop, db._loop_changed)
    db._engine, db._loop_changed = None, False

    async def ping():
        async with db.session_scope() as s:
            return (await s.execute(text("select 1"))).scalar()
    try:
        assert asyncio.run(ping()) == 1
        assert asyncio.run(ping()) == 1          # second loop: would fail with a pooled engine
        assert db._loop_changed                  # ...so the process switched to unpooled connections
    finally:
        db._engine, db._sessionmaker, db._engine_loop, db._loop_changed = saved


def test_logout_revokes_a_cached_token_at_once(http):
    from tests.conftest import auth, make_token
    tok = make_token(http)
    assert http.get("/api/auth/me", headers=auth(tok)).status_code == 200     # now cached
    assert http.post("/api/auth/logout", headers=auth(tok)).status_code == 200
    assert http.get("/api/auth/me", headers=auth(tok)).status_code == 401


def test_each_tool_call_is_audited_exactly_once(http):
    import asyncio as aio
    from sqlalchemy import func, select
    from app.db import session_scope
    from app.models import ToolCall
    from app.services import auth as auth_svc
    from tests.conftest import auth, make_token
    tok = make_token(http)
    http.post("/api/genie/chat", json={"message": "veg biryani under 400", "stream": False}, headers=auth(tok))

    async def counts():
        from app import db
        try:
            async with session_scope() as s:
                uid = (await auth_svc.resolve_token(s, tok)).id
                return (await s.execute(select(ToolCall.tool, func.count()).where(ToolCall.user_id == uid)
                                        .group_by(ToolCall.tool))).all()
        finally:
            await db.reset_engine()     # this loop ends here; don't leave its connections in the shared pool
    rows = dict(aio.run(counts()))
    assert rows.get("search_restaurants") == 1 and rows.get("get_menu", 0) >= 1
