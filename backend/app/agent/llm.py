"""LLM provider adapter (Gemini via langchain-google-genai) with honest usage/cost accounting.

Without GEMINI_API_KEY / GOOGLE_API_KEY the agent runs in 'heuristic' mode: a deterministic rule-based
intent parser. Reports always state which mode produced a result.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app.config import get_settings

log = logging.getLogger("twiggy.llm")
_llm: Any = None
_disabled_reason: str | None = None   # set when the provider returns a non-retryable error
_cooldown_until: float = 0.0          # monotonic time; skip the LLM briefly after repeated overload errors
_transient_streak: int = 0
TRANSIENT_MARKERS = ("503", "UNAVAILABLE", "504", "DEADLINE_EXCEEDED", "429", "RESOURCE_EXHAUSTED", "Timeout",
                     "timed out")

# errors that will not fix themselves on retry: wrong model name, no access, bad key
FATAL_MARKERS = ("404", "NOT_FOUND", "not found", "PERMISSION_DENIED", "403", "401", "API_KEY_INVALID",
                 "API key not valid", "UNAUTHENTICATED")


def report_failure(err: Exception) -> None:
    """Called when an LLM call fails. Non-retryable errors switch the process to heuristic mode so every
    later turn doesn't pay for the same failing request (circuit breaker)."""
    global _disabled_reason, _cooldown_until, _transient_streak
    import time
    msg = f"{type(err).__name__}: {str(err)[:300]}"
    if any(m in msg for m in TRANSIENT_MARKERS):
        # overloaded / slow model: after 2 in a row, use the rules for 60 s instead of waiting on every turn
        _transient_streak += 1
        if _transient_streak >= 2:
            _cooldown_until = time.monotonic() + 60
            _transient_streak = 0
            log.warning("Gemini overloaded; heuristic rules for the next 60 s. %s", msg)
        return
    if _disabled_reason is None and any(m in msg for m in FATAL_MARKERS):
        _disabled_reason = msg
        log.error("Gemini disabled for this process (non-retryable error); using heuristic intent rules. %s", msg)


def report_success() -> None:
    global _transient_streak
    _transient_streak = 0


def reset() -> None:
    global _disabled_reason, _llm, _cooldown_until, _transient_streak
    _disabled_reason, _llm, _cooldown_until, _transient_streak = None, None, 0.0, 0


def mode() -> str:
    st = get_settings()
    if st.llm_provider == "heuristic":
        return "heuristic"
    if st.llm_provider in ("gemini", "auto") and st.llm_key:
        return "gemini"
    return "heuristic"


def provider_info() -> dict:
    m = mode()
    return {"mode": m, "provider": "google" if m == "gemini" else "none",
            "model": get_settings().gemini_model if m == "gemini" else "heuristic-rules-v1",
            "status": ("ok" if m == "gemini" and not _disabled_reason else
                       f"disabled: {_disabled_reason}" if _disabled_reason else "not configured")}


def get_llm() -> Any | None:
    global _llm
    import time
    if mode() != "gemini" or _disabled_reason or time.monotonic() < _cooldown_until:
        return None
    if _llm is None:
        from langchain_google_genai import ChatGoogleGenerativeAI
        st = get_settings()
        _llm = ChatGoogleGenerativeAI(model=st.gemini_model, google_api_key=st.llm_key, temperature=0,
                                      max_retries=0, timeout=st.llm_timeout_seconds)
    return _llm


def set_llm(llm: Any) -> None:
    """Inject a model (tests)."""
    global _llm
    _llm = llm


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0
    exact: bool = True          # False if any call lacked provider-reported usage
    model: str | None = None
    errors: list[str] = field(default_factory=list)

    def add_message(self, msg: Any, model: str) -> None:
        self.calls += 1
        self.model = model
        um = getattr(msg, "usage_metadata", None)
        if um:
            self.input_tokens += int(um.get("input_tokens", 0))
            self.output_tokens += int(um.get("output_tokens", 0))
        else:
            self.exact = False

    def to_dict(self) -> dict:
        total = self.input_tokens + self.output_tokens
        price = get_settings().llm_pricing.get(self.model or "", None)
        cost = None
        if price and self.calls:
            cost = round(self.input_tokens / 1e6 * price[0] + self.output_tokens / 1e6 * price[1], 6)
        return {"llm_calls": self.calls, "llm_errors": len(self.errors), "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "total_tokens": total, "usage_exact": self.exact if self.calls else None,
                "cost_usd": cost, "cost_basis": ("provider-reported tokens x configured price" if cost is not None
                                                 else "no LLM calls" if not self.calls else "price unknown"),
                "model": self.model, "errors": self.errors}
