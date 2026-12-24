"""Serverless (Vercel) mode: stateless MCP, Genie calling MCP in-process, no background simulator, public Host
header. Runs a second real server with TWIGGY_SERVERLESS=1."""
import os
import subprocess
import sys
import time

import httpx
import pytest

from app.db import normalize_url
from tests.conftest import CLOCK, ROOT, TEST_DB, _free_port, auth, make_token
from tests.test_agent import Chat
from tests.test_mcp import call, fill_cart, mcp_client


@pytest.fixture(scope="module")
def sls(database):
    port = _free_port()
    env = dict(os.environ, TWIGGY_DATABASE_URL=TEST_DB, TWIGGY_CLOCK_START=CLOCK, TWIGGY_SERVERLESS="1",
               TWIGGY_LLM_PROVIDER="heuristic")
    env.pop("TWIGGY_MCP_INTERNAL_URL", None)
    env.pop("TWIGGY_SIM_ENABLED", None)
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port),
                             "--log-level", "warning"], cwd=ROOT, env=env)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(f"{base}/api/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.2)
    else:
        proc.kill()
        raise RuntimeError("serverless server did not start")
    yield base
    proc.terminate()
    proc.wait(10)


@pytest.fixture
def shttp(sls):
    with httpx.Client(base_url=sls, timeout=60) as c:
        yield c


def test_normalize_provider_urls():
    url, ca = normalize_url("postgres://u:p@ep-cool-pooler.us-east-2.aws.neon.tech/neondb?sslmode=require&channel_binding=require")
    assert url == "postgresql+asyncpg://u:p@ep-cool-pooler.us-east-2.aws.neon.tech/neondb"
    assert ca["ssl"] is True and ca["statement_cache_size"] == 0 and callable(ca["prepared_statement_name_func"])
    url, ca = normalize_url("postgresql://u:p@db.example.com:5432/x?sslmode=disable")
    assert url == "postgresql+asyncpg://u:p@db.example.com:5432/x" and ca == {}


def test_database_url_aliases(monkeypatch):
    from app.config import Settings
    for k in ("TWIGGY_DATABASE_URL", "TWIGGY_MCP_INTERNAL_URL", "TWIGGY_SIM_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgres://a:b@h/db?sslmode=require")
    assert Settings().database_url.startswith("postgres://a:b@h/db")
    monkeypatch.setenv("VERCEL", "1")
    s = Settings()
    assert s.on_vercel and s.mcp_is_stateless and not s.sim_active and s.mcp_target == "asgi"


async def test_stateless_mcp_full_flow_with_public_host(sls, shttp):
    tok = make_token(shttp, diet="nonveg", budget=5000)
    async with mcp_client(sls, tok) as c:
        assert len((await c.list_tools()).tools) == 14
        await fill_cart(c)
        cid = (await call(c, "preview_order"))["result"]["confirmation_id"]
        o = await call(c, "place_order", {"confirmation_id": cid})   # no elicitation possible -> client approval
        assert o["ok"] and o["result"]["status"] == "PLACED"
        assert (await call(c, "place_order", {"confirmation_id": cid}))["error"]["code"] == "CONFIRMATION_ALREADY_USED"
    # a public deployment Host header must be accepted (auth still required)
    r = httpx.post(f"{sls}/mcp", headers={"Host": "twiggy-genie.vercel.app", "Authorization": f"Bearer {tok}",
                                          "Accept": "application/json, text/event-stream",
                                          "Content-Type": "application/json"},
                   json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 200 and "search_restaurants" in r.text
    r = httpx.post(f"{sls}/mcp", headers={"Host": "twiggy-genie.vercel.app"}, json={})
    assert r.status_code == 401


def test_genie_uses_in_process_mcp_and_approval_gate(shttp):
    tok = make_token(shttp, diet="veg", allergens=["peanut"], budget=500, city="Delhi")
    c = Chat(shttp, tok)
    d = c.say("Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian.")
    assert d["tools"][0] == "search_restaurants" and "preview_order" in d["tools"] and d["awaiting"] == "approval"
    assert "place_order" not in c.say("looks good")["tools"]
    d = c.say("Yes, place the order")
    assert d["tools"] == ["place_order"]
    # order status advances lazily without the background ticker
    o = shttp.get("/api/orders", headers=auth(tok)).json()["orders"]
    assert len(o) == 1 and o[0]["status"] == "PLACED"


def test_health_reports_serverless(shttp):
    h = shttp.get("/api/health").json()
    assert h["ok"] and h["restaurants"] == 120
