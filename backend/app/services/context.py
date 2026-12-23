"""Time-of-day and weather context for dish suggestions.

Weather comes from Open-Meteo (free, no API key). It is optional: a slow or failed lookup returns None within
`weather_timeout_seconds` and suggestions fall back to time of day only. Suggestions are always filtered by the
backend safety layer, so context can only re-rank dishes the user is allowed to have.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock, safety
from app.config import get_settings
from app.models import Profile, Restaurant
from app.services import catalog

log = logging.getLogger("twiggy.context")

# slot -> (label, preferred courses, keywords)
SLOTS = {
    "breakfast": ("breakfast", {"Breakfast"},
                  ["idli", "dosa", "upma", "vada", "paratha", "poha", "sambar"]),
    "lunch": ("lunch", {"Main Course", "Rice & Noodles", "Healthy Bowl"},
              ["thali", "rice", "dal", "biryani", "curry", "khichdi", "bowl", "salad"]),
    "snacks": ("evening snacks", {"Snack"},
               ["chaat", "puri", "pav", "dabeli", "roll", "bhel", "vada", "sprouts"]),
    "dinner": ("dinner", {"Main Course", "Rice & Noodles"},
               ["biryani", "curry", "paneer", "masala", "makhani", "josh", "chicken", "dal", "thali"]),
    "late_night": ("a late-night bite", {"Snack", "Dessert", "Rice & Noodles"},
                   ["noodles", "fried rice", "roll", "biryani", "brownie", "jamun", "pav"]),
}
WEATHER_KEYWORDS = {
    "rainy": ["vada", "pav", "bhaji", "khichdi", "chaat", "fry", "sambar", "dosa"],
    "hot": ["salad", "custard", "rasmalai", "sprouts", "quinoa", "lemon rice", "curd", "bowl"],
    "cold": ["curry", "biryani", "dal", "paratha", "khichdi", "josh", "masala", "jamun"],
}
WEATHER_LABEL = {"rainy": "rainy", "hot": "hot", "cold": "chilly", "pleasant": "pleasant"}
RAIN_CODES = set(range(51, 68)) | set(range(80, 83)) | set(range(95, 100))

_weather_cache: dict[str, tuple[float, dict | None]] = {}


def time_slot(now: datetime) -> str:
    h = now.hour + now.minute / 60
    if 6 <= h < 11:
        return "breakfast"
    if 11 <= h < 15.5:
        return "lunch"
    if 15.5 <= h < 19:
        return "snacks"
    if 19 <= h < 23:
        return "dinner"
    return "late_night"


@dataclass
class Weather:
    condition: str            # rainy | hot | cold | pleasant
    temperature_c: float | None
    source: str               # open-meteo | override

    def to_dict(self) -> dict:
        return asdict(self)


def classify(temp: float | None, precipitation: float | None, code: int | None) -> str:
    if (precipitation or 0) > 0.2 or (code in RAIN_CODES if code is not None else False):
        return "rainy"
    if temp is not None and temp >= 32:
        return "hot"
    if temp is not None and temp <= 18:
        return "cold"
    return "pleasant"


async def weather_for(lat: float, lng: float, city: str) -> Weather | None:
    st = get_settings()
    if st.weather_override:            # e.g. "rainy,24" for demos and deterministic tests
        cond, _, t = st.weather_override.partition(",")
        return Weather(cond.strip(), float(t) if t.strip() else None, "override")
    if not st.weather_enabled:
        return None
    key = city.lower()
    hit = _weather_cache.get(key)
    if hit and time.monotonic() - hit[0] < 1800:
        return Weather(**hit[1]) if hit[1] else None
    data = None
    try:
        async with httpx.AsyncClient(timeout=st.weather_timeout_seconds) as c:
            r = await c.get("https://api.open-meteo.com/v1/forecast",
                            params={"latitude": round(lat, 3), "longitude": round(lng, 3),
                                    "current": "temperature_2m,precipitation,weather_code"})
            r.raise_for_status()
            cur = r.json().get("current", {})
            temp = cur.get("temperature_2m")
            data = Weather(classify(temp, cur.get("precipitation"), cur.get("weather_code")), temp,
                           "open-meteo").to_dict()
    except Exception as e:  # weather is a nice-to-have; never fail a request because of it
        log.info("weather lookup failed for %s: %s", city, type(e).__name__)
    _weather_cache[key] = (time.monotonic(), data)
    return Weather(**data) if data else None


async def context_for(s: AsyncSession, profile: Profile) -> dict:
    now = clock.now()
    slot = time_slot(now)
    point = await catalog.delivery_point(s, profile)
    city = catalog.canonical_city(profile.city) or profile.city
    w = await weather_for(point[0], point[1], city) if point else None
    label = SLOTS[slot][0]
    if w and w.condition != "pleasant":
        headline = f"It's a {WEATHER_LABEL[w.condition]} {'day' if slot in ('breakfast', 'lunch') else 'evening'} in {city}"
    else:
        headline = f"Ideas for {label} in {city}"
    return {"time_slot": slot, "time_label": label, "local_time": now.strftime("%H:%M"), "city": city,
            "weather": w.to_dict() if w else None, "headline": headline}


def _kw_hit(text: str, words: list[str]) -> list[str]:
    return [w for w in words if re.search(rf"\b{re.escape(w)}", text)]


async def suggest(s: AsyncSession, profile: Profile, limit: int = 6, max_price: int | None = None) -> dict:
    ctx = await context_for(s, profile)
    slot = ctx["time_slot"]
    _, courses, slot_words = SLOTS[slot]
    wcond = (ctx["weather"] or {}).get("condition")
    weather_words = WEATHER_KEYWORDS.get(wcond, [])
    diet, allergens = profile.diet.value, list(profile.allergens or [])
    budget = max_price or profile.default_budget
    point = await catalog.delivery_point(s, profile)
    rests = (await s.execute(select(Restaurant).where(func.lower(Restaurant.city) == ctx["city"].lower(),
                                                      Restaurant.is_fixture.is_(False)))).scalars().all()
    now = clock.now()
    scored = []
    for r in rests:
        if not safety.is_open(r.opening_hours, r.accepting_orders, now):
            continue
        eta = catalog.compute_eta(r, point, catalog.restaurant_prep(r))
        st = get_settings()
        for d in r.dishes:
            if safety.check_dish(d, diet, allergens):
                continue
            if budget is not None:   # the whole order (dish + delivery + platform fee) must fit the budget
                total = d.price + catalog.delivery_fee(d.price, eta.distance_km) + st.platform_fee
                if total > budget:
                    continue
            text = f"{d.name} {d.course}".lower()
            reasons, score = [], 0.0
            if d.course in courses:
                score += 2
                reasons.append(f"a {ctx['time_label']} favourite")
            sw = _kw_hit(text, slot_words)
            if sw:
                score += 1.5
                if not reasons:
                    reasons.append(f"good for {ctx['time_label']}")
            ww = _kw_hit(text, weather_words)
            if ww:
                score += 2.5
                reasons.insert(0, f"great for {WEATHER_LABEL[wcond]} weather")
            if score == 0:
                continue
            score += (r.rating or 3.5) / 5 + (d.rating or 3.5) / 5 - eta.eta_minutes / 120
            scored.append((score, d, r, eta, reasons))
    scored.sort(key=lambda x: -x[0])
    picked, seen = [], set()
    for sc, d, r, eta, reasons in scored:
        if r.id in seen:
            continue
        seen.add(r.id)
        picked.append({"dish_id": d.id, "name": d.name, "price": d.price, "diet": d.diet.value,
                       "spice_level": d.spice_level, "jain_friendly": d.jain_friendly, "allergens": d.allergens, "course": d.course,
                       "restaurant_id": r.id, "restaurant_name": r.name, "eta_minutes": catalog.compute_eta(
                           r, point, d.prep_minutes).eta_minutes, "reason": reasons[0] if reasons else ""})
        if len(picked) >= limit:
            break
    prompts = {
        "breakfast": ["Dosa or idli for breakfast under ₹250", "Something light for breakfast"],
        "lunch": ["A filling lunch under ₹400", "Biryani for lunch"],
        "snacks": ["Evening snacks under ₹200", "Pani puri or bhel puri"],
        "dinner": ["Dinner under ₹500", "Something spicy for dinner"],
        "late_night": ["A late-night snack", "Something sweet"],
    }[slot]
    if wcond == "rainy":
        prompts = ["Vada pav for the rain"] + prompts
    elif wcond == "hot":
        prompts = ["Something light — a salad or fruit custard"] + prompts
    elif wcond == "cold":
        prompts = ["Something warm, like dal makhani"] + prompts
    return {**ctx, "applied_diet": diet, "applied_allergens": allergens, "suggestions": picked,
            "prompts": prompts[:3]}
