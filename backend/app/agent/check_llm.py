"""Check the Gemini configuration with one real, tiny structured-output call.

    python -m app.agent.check_llm                    # uses GEMINI_API_KEY / TWIGGY_GEMINI_MODEL from .env
    python -m app.agent.check_llm --model gemini-3.7-flash

Exit code 0 = the agent will use Gemini; 1 = it will fall back to heuristic rules (reason printed).
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from app.config import get_settings


async def main(model: str | None) -> int:
    st = get_settings()
    key = st.llm_key
    model = model or st.gemini_model
    if not key:
        print("FAIL: no GEMINI_API_KEY / GOOGLE_API_KEY found (checked environment, ../.env and .env).")
        return 1
    print(f"key: {key[:4]}…{key[-4:]} ({len(key)} chars) · model: {model}")
    from langchain_google_genai import ChatGoogleGenerativeAI

    from app.agent.nlu import TurnIntent
    llm = ChatGoogleGenerativeAI(model=model, google_api_key=key, temperature=0, max_retries=0, timeout=30)
    try:
        res = await llm.with_structured_output(TurnIntent, include_raw=True).ainvoke(
            [("system", "Convert the food-ordering message into a TurnIntent."),
             ("human", "Order something spicy under Rs 300, no peanuts, I'm vegetarian")])
    except Exception as e:
        msg = f"{type(e).__name__}: {e}"
        print("FAIL:", msg[:600])
        if "404" in msg or "NOT_FOUND" in msg.upper():
            print("hint: this key has no access to that model. Try --model gemini-3.6-flash or gemini-3.7-flash, "
                  "then set TWIGGY_GEMINI_MODEL in .env.")
        elif any(m in msg for m in ("API_KEY_INVALID", "API key not valid", "401", "403", "PERMISSION_DENIED")):
            print("hint: the key is invalid or not enabled for the Gemini API. Create one at "
                  "https://aistudio.google.com/apikey")
        return 1
    parsed, raw = res.get("parsed"), res.get("raw")
    um = getattr(raw, "usage_metadata", None) or {}
    print("OK: parsed intent ->", parsed.model_dump(exclude_none=True, exclude_defaults=True) if parsed else None)
    print(f"usage: input {um.get('input_tokens', '?')} / output {um.get('output_tokens', '?')} tokens")
    price = st.llm_pricing.get(model)
    print("pricing configured:", price if price else "NO (add it to TWIGGY_LLM_PRICING_JSON for cost reporting)")
    return 0 if parsed else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None)
    sys.exit(asyncio.run(main(ap.parse_args().model)))
