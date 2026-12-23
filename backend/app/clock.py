"""Injectable clock. All business logic reads time from here so tests and evals are deterministic."""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.config import get_settings

_override: datetime | None = None
_start_wall: float = time.monotonic()
_start_at: datetime | None = None


def tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def _parse(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=tz())


def now() -> datetime:
    if _override is not None:
        return _override
    global _start_at
    cs = get_settings().clock_start
    if cs:
        if _start_at is None:
            _start_at = _parse(cs)
        return _start_at + timedelta(seconds=time.monotonic() - _start_wall)
    return datetime.now(tz())


def set_now(dt: datetime | str | None) -> None:
    """Freeze the clock (tests). None returns to normal behaviour."""
    global _override
    _override = _parse(dt) if isinstance(dt, str) else dt


def advance(**kw) -> datetime:
    global _override
    _override = now() + timedelta(**kw)
    return _override
