"""Genie chat API. Streams real agent events (tool_start/tool_end with actual MCP results, cards, tokens)."""
from __future__ import annotations

import asyncio
import json
import time
import uuid

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import llm as llm_mod
from app.agent.graph import run_turn
from app.agent.mcp_client import GenieMCP
from app.api.deps import Principal, current
from app.api.schemas import ChatIn
from app.db import get_session, session_scope
from app.errors import NotFound
from app.models import Conversation, Message, Profile
from app.services import cart as cart_svc

CART_TOOLS = {"add_to_cart", "remove_from_cart", "preview_order", "place_order", "checkout_group_order"}

router = APIRouter(prefix="/api/genie")


async def _load_conversation(s: AsyncSession, user_id: uuid.UUID, cid: str | None) -> Conversation:
    if cid:
        try:
            conv = await s.get(Conversation, uuid.UUID(cid))
        except ValueError:
            conv = None
        if not conv or conv.user_id != user_id:
            raise NotFound("CONVERSATION_NOT_FOUND", "Conversation not found.")
        return conv
    conv = Conversation(user_id=user_id, state={})
    s.add(conv)
    await s.flush()
    return conv


async def _turn(me: Principal, body: ChatIn, emit) -> dict:
    t0 = time.perf_counter()
    async with session_scope() as s:
        conv = await _load_conversation(s, me.user.id, body.conversation_id)
        conv_id, state = str(conv.id), dict(conv.state or {})
        if conv.title == "New chat":
            conv.title = body.message[:60]
        s.add(Message(conversation_id=conv.id, role="user", content=body.message))
    await emit({"type": "conversation", "conversation_id": conv_id})
    p = me.profile
    usage = llm_mod.Usage()
    info = llm_mod.provider_info()
    runtime = {"llm": llm_mod.get_llm(), "usage": usage, "model": info["model"], "user_id": me.user.id,
               "profile": {"diet": p.diet.value, "allergens": list(p.allergens or []), "city": p.city,
                           "default_budget": p.default_budget}}
    async with GenieMCP(me.token, conv_id, emit) as client:
        runtime["mcp"] = client
        new_state = await run_turn(state, body.message, runtime)
        trace = client.trace
    reply = new_state.get("reply", "")
    cards = new_state.pop("cards", [])
    persisted = {k: v for k, v in new_state.items() if k not in ("reply", "intent")}
    u = usage.to_dict()
    async with session_scope() as s:
        conv = await s.get(Conversation, uuid.UUID(conv_id))
        conv.state = persisted
        s.add(Message(conversation_id=conv.id, role="assistant", content=reply, trace=trace, usage=u))
    for c in cards:
        await emit({"type": "card", "card": c["type"], "data": c["data"]})
    cart = None
    if any(t.get("tool") in CART_TOOLS for t in trace):
        # authoritative cart after this turn, so the cart panel never shows a stale state
        async with session_scope() as s:
            prof = await s.get(Profile, me.user.id)
            cart = await cart_svc.cart_view(s, await cart_svc.get_cart(s, me.user.id), prof)
        await emit({"type": "cart", "data": cart})
    return {"conversation_id": conv_id, "reply": reply, "trace": trace, "cards": cards, "cart": cart,
            "awaiting": new_state.get("awaiting"), "pending_confirmation": new_state.get("pending_confirmation"),
            "intent": new_state.get("intent"), "usage": u, "agent": info, "lang": new_state.get("lang", "en"),
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}


@router.post("/chat")
async def chat(body: ChatIn, me: Principal = Depends(current)):
    if not body.stream:
        async def noop(_):
            return None
        return JSONResponse(await _turn(me, body, noop))

    q: asyncio.Queue = asyncio.Queue()

    async def emit(ev: dict):
        await q.put(ev)

    async def worker():
        try:
            res = await _turn(me, body, emit)
            text = res["reply"]
            for i in range(0, len(text), 24):  # stream the reply in chunks
                await q.put({"type": "token", "text": text[i:i + 24]})
            # "done" repeats the cards and cart so the client can reconcile even if an earlier event was lost
            await q.put({"type": "done", **{k: res[k] for k in ("conversation_id", "awaiting", "pending_confirmation",
                                                                 "usage", "agent", "latency_ms", "reply", "lang",
                                                                 "cards", "cart")}})
        except Exception as e:
            await q.put({"type": "error", "message": getattr(e, "message", None) or "Genie hit an error. Please retry."})
        finally:
            await q.put(None)

    async def gen():
        task = asyncio.create_task(worker())
        try:
            while True:
                ev = await q.get()
                if ev is None:
                    break
                yield f"data: {json.dumps(ev, default=str)}\n\n"
        finally:
            if not task.done():
                task.cancel()
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})


@router.get("/conversations")
async def conversations(me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function")):
    rows = (await s.execute(select(Conversation).where(Conversation.user_id == me.user.id)
                            .order_by(Conversation.updated_at.desc()).limit(30))).scalars().all()
    return {"conversations": [{"id": str(c.id), "title": c.title, "updated_at": c.updated_at.isoformat()}
                              for c in rows]}


@router.get("/conversations/{cid}")
async def conversation(cid: str, me: Principal = Depends(current), s: AsyncSession = Depends(get_session, scope="function")):
    conv = await _load_conversation(s, me.user.id, cid)
    msgs = (await s.execute(select(Message).where(Message.conversation_id == conv.id).order_by(Message.id))
            ).scalars().all()
    return {"id": str(conv.id), "title": conv.title,
            "awaiting": (conv.state or {}).get("awaiting"),
            "pending_confirmation": (conv.state or {}).get("pending_confirmation"),
            "messages": [{"role": m.role, "content": m.content, "trace": m.trace,
                          "created_at": m.created_at.isoformat()} for m in msgs]}
