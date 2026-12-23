"""Test harness: real PostgreSQL (TWIGGY_TEST_DATABASE_URL), real dataset, and a real uvicorn server subprocess
for HTTP/MCP/agent tests (so MCP is exercised over Streamable HTTP exactly like external clients)."""
from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT.parent / "data"
TEST_DB = os.environ.get("TWIGGY_TEST_DATABASE_URL", "postgresql+asyncpg://postgres@127.0.0.1:5432/twiggy_test")
CLOCK = "2026-12-21T13:00:00+05:30"   # Monday lunch time, IST

os.environ["TWIGGY_DATABASE_URL"] = TEST_DB
os.environ["TWIGGY_CLOCK_START"] = CLOCK
os.environ["TWIGGY_SIM_ENABLED"] = "false"
os.environ["TWIGGY_INCLUDE_FIXTURES"] = "true"     # the security fixtures are visible to tests only
os.environ.setdefault("TWIGGY_SIGNUP_RATE_PER_MINUTE", "100000")   # the suite signs up many users quickly
os.environ.setdefault("TWIGGY_LOGIN_IP_RATE_PER_MINUTE", "100000")  # (the per-account limit stays at its default)
os.environ.setdefault("TWIGGY_LLM_PROVIDER", "heuristic")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PORT = int(os.environ.get("TWIGGY_TEST_PORT", _free_port()))
BASE = f"http://127.0.0.1:{PORT}"
os.environ["TWIGGY_MCP_INTERNAL_URL"] = f"{BASE}/mcp/"


async def _reset_db() -> None:
    from sqlalchemy import text

    from app.db import Base, engine, reset_engine
    import app.models  # noqa: F401
    eng = engine()
    async with eng.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(Base.metadata.create_all)
    await reset_engine()


@pytest.fixture(scope="session", autouse=True)
def database():
    """Fresh schema + the real 120/3000 dataset + security fixtures, once per test session."""
    from app.config import get_settings
    get_settings.cache_clear()
    from app.db import reset_engine
    from app.ingest import ingest

    async def setup():
        await _reset_db()
        r = await ingest(DATA, "json", fixtures=True)
        await reset_engine()
        return r
    rep = asyncio.run(setup())
    assert rep["db_restaurants"] == 120 and rep["db_dishes"] == 3000, rep
    return rep


@pytest.fixture(scope="session")
def server(database):
    env = dict(os.environ, TWIGGY_DATABASE_URL=TEST_DB, TWIGGY_CLOCK_START=CLOCK, TWIGGY_SIM_ENABLED="false",
               TWIGGY_INCLUDE_FIXTURES="true", TWIGGY_SIGNUP_RATE_PER_MINUTE="100000",
               TWIGGY_LOGIN_IP_RATE_PER_MINUTE="100000",
               TWIGGY_MCP_INTERNAL_URL=f"{BASE}/mcp/", TWIGGY_LLM_PROVIDER="heuristic",
               TWIGGY_WEATHER_OVERRIDE="rainy,24")   # deterministic weather for suggestion tests
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT),
                             "--log-level", "warning"], cwd=ROOT, env=env)
    for _ in range(100):
        try:
            if httpx.get(f"{BASE}/api/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.2)
    else:
        proc.kill()
        raise RuntimeError("server did not start")
    yield BASE
    proc.terminate()
    proc.wait(10)


@pytest.fixture
def http(server):
    with httpx.Client(base_url=server, timeout=60) as c:
        yield c


def make_token(http: httpx.Client, diet="veg", allergens=None, city="Hyderabad", budget=500) -> str:
    r = http.post("/api/eval/token", json={"diet": diet, "allergens": allergens or [], "city": city,
                                           "budget": budget})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def auth(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture
def token(http):
    return make_token(http)
