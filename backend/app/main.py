"""ASGI entrypoint: FastAPI (REST + Genie) and the MCP Streamable HTTP endpoint at /mcp."""
from __future__ import annotations

import asyncio
import contextlib
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.genie import router as genie_router
from app.api.routes import router
from app.config import get_settings
from app.db import session_scope
from app.errors import DomainError
from app.mcp_server import build_mcp_asgi, mcp
from app.services import orders

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("twiggy")


async def _simulator_loop() -> None:
    st = get_settings()
    while True:
        try:
            async with session_scope() as s:
                await orders.simulator_tick(s)
        except Exception:
            log.exception("simulator tick failed")
        await asyncio.sleep(st.sim_tick_seconds)


mcp_asgi = build_mcp_asgi()  # must be built before session_manager.run()


async def _check_catalogue() -> None:
    """Warn loudly when the database is not serving exactly the official dataset."""
    try:
        from app.db import session_scope
        from app.services.catalog import catalogue_status
        async with session_scope() as s:
            st = await catalogue_status(s)
        if not st["official"]:
            logging.getLogger("twiggy").warning(
                "CATALOGUE IS NOT THE OFFICIAL DATASET: %s restaurants (%s not in the dataset, %s missing), %s dishes. "
                "%s", st["restaurants"], st["extra_restaurants"], st["missing_restaurants"], st["dishes"], st["fix"])
    except Exception as e:  # noqa: BLE001 - a health warning must never stop the server
        logging.getLogger("twiggy").warning("catalogue check skipped: %s", e)


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    if not get_settings().on_vercel:
        await _check_catalogue()
    task = asyncio.create_task(_simulator_loop()) if get_settings().sim_active else None
    async with mcp.session_manager.run():
        yield
    if task:
        task.cancel()


app = FastAPI(title="Twiggy Genie API", version="1.0.0", lifespan=lifespan,
              description="REST API for the Genie web app. The MCP endpoint is served at /mcp.")
api = app  # backwards-compatible name
class WebCORS:
    """CORS for the web API only. /mcp keeps its own permissive CORS (bearer-token protected, and browser
    clients such as MCP Inspector run on other origins)."""

    def __init__(self, app: ASGIApp, **kw):
        self.app = app
        self.cors = CORSMiddleware(app, **kw)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] in ("/mcp", "/mcp/"):
            return await self.app(scope, receive, send)
        return await self.cors(scope, receive, send)


api.add_middleware(WebCORS, allow_origins=get_settings().cors_origins, allow_credentials=False,
                   allow_methods=["*"], allow_headers=["*"])
api.include_router(router)
api.include_router(genie_router)


@api.exception_handler(DomainError)
async def _domain_error(_: Request, e: DomainError):
    return JSONResponse({"error": e.to_dict()}, status_code=e.status)


@api.exception_handler(RequestValidationError)
async def _validation_error(_: Request, e: RequestValidationError):
    errs = [{"loc": list(x.get("loc", [])), "msg": x.get("msg")} for x in e.errors()]
    return JSONResponse({"error": {"code": "VALIDATION_ERROR", "message": "Invalid request.",
                                   "details": {"errors": errs}}}, status_code=422)


class _AtRoot:
    """Present /mcp and /mcp/ to the MCP app as "/" (it is built with streamable_http_path="/")."""

    def __init__(self, inner: ASGIApp):
        self.inner = inner

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.inner(dict(scope, path="/", raw_path=b"/"), receive, send)


# exact routes (no 307 redirect between /mcp and /mcp/), registered on the FastAPI app itself so Vercel's
# FastAPI runtime serves everything from one `app` instance
for _p in ("/mcp", "/mcp/"):
    app.router.routes.insert(0, Route(_p, endpoint=_AtRoot(mcp_asgi), methods=["GET", "POST", "DELETE", "OPTIONS"]))
