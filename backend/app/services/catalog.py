"""Restaurant search, menus, ETA and fees. Pure reads; eligibility comes from the safety layer."""
from __future__ import annotations

import math
import re
import statistics
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock, safety
from app.config import get_settings
from app.errors import NotFound
from app.models import Dish, Profile, Restaurant

# The dataset's six cities, plus the other names people use for them.
CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]
CITY_ALIASES = {"bengaluru": "Bengaluru", "bangalore": "Bengaluru", "blr": "Bengaluru", "bombay": "Mumbai",
                "delhi": "Delhi", "new delhi": "Delhi", "delhi ncr": "Delhi", "madras": "Chennai",
                "secunderabad": "Hyderabad", "poona": "Pune", "pune": "Pune", "mumbai": "Mumbai",
                "hyderabad": "Hyderabad", "chennai": "Chennai"}
# dataset spice_level is 0..5
SPICE_NAMES = {0: "not spicy", 1: "mild", 2: "medium", 3: "spicy", 4: "very spicy", 5: "extra hot"}
DIET_STRICTNESS = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}
_centroids: dict[str, tuple[float, float]] = {}


def canonical_city(city: str | None) -> str | None:
    if not city:
        return None
    c = city.strip()
    return CITY_ALIASES.get(c.lower(), c[:1].upper() + c[1:].lower() if c.islower() or c.isupper() else c)


def stricter_diet(a: str, b: str | None) -> str:
    if not b:
        return a
    b = safety.normalize_diet(b)
    return a if DIET_STRICTNESS[a] >= DIET_STRICTNESS[b] else b


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


async def city_centroid(s: AsyncSession, city: str) -> tuple[float, float] | None:
    if city in _centroids:
        return _centroids[city]
    row = (await s.execute(select(func.avg(Restaurant.latitude), func.avg(Restaurant.longitude))
                           .where(func.lower(Restaurant.city) == city.lower(), Restaurant.is_fixture.is_(False)))).one()
    if row[0] is None:
        return None
    _centroids[city] = (float(row[0]), float(row[1]))
    return _centroids[city]


async def delivery_point(s: AsyncSession, profile: Profile) -> tuple[float, float] | None:
    if profile.latitude is not None and profile.longitude is not None:
        return profile.latitude, profile.longitude
    return await city_centroid(s, canonical_city(profile.city) or profile.city)


@dataclass
class Eta:
    distance_km: float
    travel_minutes: int
    prep_minutes: int
    eta_minutes: int


def compute_eta(rest: Restaurant, point: tuple[float, float] | None, prep_minutes: int) -> Eta:
    """ETA = dish preparation time + travel time from the restaurant's lat/lng to the delivery point
    (haversine x road factor at rider speed). Deterministic; an optional handover buffer defaults to 0."""
    st = get_settings()
    if point is None:
        km = 10.0  # unknown delivery point: conservative fixed distance
    else:
        km = haversine_km(rest.latitude, rest.longitude, point[0], point[1]) * st.road_factor
    travel = math.ceil(km / st.rider_speed_kmph * 60)
    return Eta(round(km, 2), travel, prep_minutes, prep_minutes + travel + st.handover_minutes)


def restaurant_prep(rest: Restaurant) -> int:
    preps = [d.prep_minutes for d in rest.dishes] or [15]
    return int(statistics.median(preps))


def delivery_fee(subtotal: int, distance_km: float) -> int:
    st = get_settings()
    if subtotal >= st.free_delivery_above:
        return 0
    extra = max(0.0, distance_km - st.delivery_free_km)
    return int(min(st.delivery_base_fee + math.ceil(extra) * st.delivery_per_km_fee, st.delivery_fee_cap))


def untrusted(text: str, limit: int = 400) -> str:
    """External dataset text is returned only inside this envelope; control chars removed, length capped."""
    t = re.sub(r"[\x00-\x1f\x7f]", " ", text or "")[:limit]
    return t


def dish_view(d: Dish, diet: str, allergens: list[str]) -> dict:
    v = safety.check_dish(d, diet, allergens)
    return {
        "dish_id": d.id, "name": d.name, "price": d.price, "diet": d.diet.value,
        "jain_friendly": d.jain_friendly, "spice_level": d.spice_level,
        "allergens": d.allergens, "allergen_info_known": d.allergens is not None,
        "inferred_allergens": list(d.inferred_allergens or []),
        "prep_minutes": d.prep_minutes, "rating": d.rating, "course": d.course, "cuisine": d.cuisine,
        "available": d.available, "eligible": not v, "ineligible_reasons": [x.to_dict() for x in v],
        "untrusted_description": untrusted(d.description_untrusted, 200),
    }


QUERY_STOPWORDS = {"food", "dish", "dishes", "something", "order", "want", "please", "get", "some", "the", "for",
                   "and", "with", "from", "any", "good", "nice", "tasty", "light", "office", "team", "meal", "item",
                   "items", "two", "three", "four", "five", "one", "plate", "plates", "portion", "portions", "lunch",
                   "dinner", "breakfast"}
QUERY_SYNONYMS = {"sweet": "dessert", "sweets": "dessert", "mithai": "dessert", "curry": "curry|masala|makhani|josh",
                  "noodle": "noodle", "rice": "rice|biryani|khichdi", "chaat": "chaat|puri|bhel|dabeli",
                  "salad": "salad|bowl", "bowl": "bowl|salad", "chicken": "chicken", "veg": "veg|paneer|dal|aloo"}


def query_words(q: str | None) -> list[str]:
    out = []
    for w in re.findall(r"[a-z]+", (q or "").lower()):
        if len(w) < 3 or w in QUERY_STOPWORDS:
            continue
        if len(w) > 4 and w.endswith("es") and w[:-2] in ("dosa", "biryani"):
            w = w[:-2]
        elif len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]        # biryanis -> biryani, dosas -> dosa, noodles -> noodle
        out.append(w)
    return out


def _matches_query(d: Dish, q: str | None) -> bool:
    """Every meaningful word of the query must appear in the dish's name, cuisine or course
    ("paneer biryani" matches Paneer Biryani, never Kadai Paneer)."""
    words = query_words(q)
    if not words:
        return True
    hay = f"{d.name} {d.cuisine} {d.course}".lower()
    return all(re.search(QUERY_SYNONYMS.get(w, re.escape(w)), hay) for w in words)


def name_match(r: Restaurant, wanted: str | None) -> str | None:
    """'exact' when every word of the requested name is in the restaurant's name; 'number' when only the trailing
    number matches (dataset names end with their number, e.g. 'Dosa Junction 7'); None otherwise."""
    if not wanted:
        return "exact"
    w = re.sub(r"[^a-z0-9 ]", " ", wanted.lower()).split()
    n = re.sub(r"[^a-z0-9 ]", " ", r.name.lower()).split()
    if w and all(x in n for x in w):
        return "exact"
    num = [x for x in w if x.isdigit()]
    if num and n and n[-1] == num[-1]:
        return "number"
    return None


CUISINE_GROUPS = {
    "chinese": ["chinese", "indo chinese", "asian", "thai", "japanese", "korean", "burmese", "nepalese", "malaysian",
                "indonesian", "vietnamese", "sri lankan"],
    "south indian": ["south indian", "kerala", "tamil", "karnataka", "andhra", "chettinad", "mangalorean", "udupi",
                     "hyderabadi", "kongunadu", "coorg"],
    "north indian": ["north indian", "punjabi", "awadhi", "mughlai", "kashmiri", "rajasthani", "lucknowi",
                     "uttar pradesh", "haryana", "himachal"],
    "italian": ["italian"], "continental": ["continental", "european", "french", "british"],
    "bengali": ["bengali", "oriya", "assamese", "north east"],
    "mexican": ["mexican"], "thai": ["thai"],
}


def cuisine_matches(dish_cuisine: str, wanted: str | None) -> bool:
    if not wanted:
        return True
    w = wanted.lower().strip()
    group = CUISINE_GROUPS.get(w, [w])
    dc = dish_cuisine.lower()
    return any(g in dc for g in group)


def _spice_ok(d: Dish, min_spice: int | None, max_spice: int | None) -> bool:
    lvl = d.spice_level
    if min_spice is not None and (lvl is None or lvl < min_spice):
        return False
    if max_spice is not None and (lvl is None or lvl > max_spice):
        return False
    return True


def hidden(r: Restaurant | None) -> bool:
    """Only the official dataset is served; test fixtures are invisible unless TWIGGY_INCLUDE_FIXTURES is set."""
    return r is None or (r.is_fixture and not get_settings().include_fixtures)


async def get_restaurant(s: AsyncSession, restaurant_id: str) -> Restaurant:
    r = await s.get(Restaurant, restaurant_id)
    if hidden(r):
        raise NotFound("RESTAURANT_NOT_FOUND", f"Restaurant '{restaurant_id}' not found.")
    return r


async def search_restaurants(s: AsyncSession, profile: Profile, *, city: str | None = None,
                             cuisine: str | None = None, diet: str | None = None, max_budget: int | None = None,
                             min_rating: float | None = None, max_eta_minutes: int | None = None,
                             open_only: bool = True, query: str | None = None, min_spice: int | None = None,
                             max_spice: int | None = None, limit: int = 10,
                             exclude_allergens: list[str] | None = None, restaurant_name: str | None = None) -> dict:
    city_c = canonical_city(city) or canonical_city(profile.city)
    eff_diet = stricter_diet(profile.diet.value, diet)
    allergens = sorted(set(profile.allergens or []) | set(safety.normalize_allergens(exclude_allergens)))
    point = await delivery_point(s, profile) if not city or canonical_city(city) == canonical_city(profile.city) \
        else await city_centroid(s, city_c)
    q = select(Restaurant).where(func.lower(Restaurant.city) == (city_c or "").lower())
    if not get_settings().include_fixtures:
        q = q.where(Restaurant.is_fixture.is_(False))
    rests = (await s.execute(q)
             ).scalars().all()
    now = clock.now()
    results, excluded = [], {"closed": 0, "eta": 0, "rating": 0, "cuisine": 0, "no_eligible_dish": 0, "name": 0}
    matches = {r.id: name_match(r, restaurant_name) for r in rests}
    if restaurant_name and any(m == "exact" for m in matches.values()):
        matches = {k: (v if v == "exact" else None) for k, v in matches.items()}   # a real name match wins
    closed_named = []
    for r in rests:
        if not matches[r.id]:
            excluded["name"] += 1
            continue
        open_now = safety.is_open(r.opening_hours, r.accepting_orders, now)
        if restaurant_name and not open_now:
            closed_named.append({"restaurant_id": r.id, "name": r.name})
        if open_only and not open_now:
            excluded["closed"] += 1
            continue
        if min_rating is not None and (r.rating or 0) < min_rating:
            excluded["rating"] += 1
            continue
        cuisine_hit = True
        if cuisine:
            cq = cuisine.lower()
            cuisine_hit = any(cq in c.lower() or c.lower() in cq for c in r.cuisines) or \
                any(cq in d.cuisine.lower() for d in r.dishes)
            if not cuisine_hit:
                excluded["cuisine"] += 1
                continue
        eta = compute_eta(r, point, restaurant_prep(r))
        elig = [d for d in r.dishes if not safety.check_dish(d, eff_diet, allergens)
                and (max_budget is None or d.price <= max_budget)
                and _matches_query(d, query) and _spice_ok(d, min_spice, max_spice)]
        if not elig:
            excluded["no_eligible_dish"] += 1
            continue
        if max_eta_minutes is not None:
            # each dish has its own prep time: keep the restaurant if at least one fitting dish arrives in time
            elig = [d for d in elig if compute_eta(r, point, d.prep_minutes).eta_minutes <= max_eta_minutes]
            if not elig:
                excluded["eta"] += 1
                continue
            eta = compute_eta(r, point, min(d.prep_minutes for d in elig))
        results.append({
            "restaurant_id": r.id, "name": r.name, "city": r.city, "locality": r.locality,
            "cuisines": r.cuisines, "rating": r.rating, "is_open": open_now, "price_band": r.price_band,
            "name_match": matches[r.id] if restaurant_name else None,
            "eta_minutes": eta.eta_minutes, "distance_km": eta.distance_km,
            "eligible_dish_count": len(elig),
            "price_range": [min(d.price for d in elig), max(d.price for d in elig)],
            "sample_dishes": [d.name for d in sorted(elig, key=lambda d: d.price)[:3]],
            "untrusted_description": untrusted(r.description_untrusted),
        })
    results.sort(key=lambda x: (-(x["rating"] or 0), x["eta_minutes"]))
    out = {"city": city_c, "applied_diet": eff_diet, "applied_allergens": allergens,
           "count": len(results[:limit]), "restaurants": results[:limit], "excluded_counts": excluded}
    if restaurant_name:
        out["requested_restaurant"] = restaurant_name
        out["requested_restaurant_found"] = any(m == "exact" for m in matches.values())
        out["requested_restaurant_closed"] = closed_named
    return out


async def get_menu(s: AsyncSession, profile: Profile, restaurant_id: str, *, eligible_only: bool = False,
                   max_price: int | None = None, min_spice: int | None = None, max_spice: int | None = None,
                   query: str | None = None, diet: str | None = None,
                   exclude_allergens: list[str] | None = None, cuisine: str | None = None) -> dict:
    r = await get_restaurant(s, restaurant_id)
    diet = stricter_diet(profile.diet.value, diet)
    allergens = sorted(set(profile.allergens or []) | set(safety.normalize_allergens(exclude_allergens)))
    point = await delivery_point(s, profile)
    eta = compute_eta(r, point, restaurant_prep(r))
    dishes = []
    for d in sorted(r.dishes, key=lambda d: (d.course, d.price)):
        if max_price is not None and d.price > max_price:
            continue
        if not _spice_ok(d, min_spice, max_spice) or not _matches_query(d, query):
            continue
        if not cuisine_matches(d.cuisine, cuisine):
            continue
        dv = dish_view(d, diet, allergens)
        if eligible_only and not dv["eligible"]:
            continue
        dv["eta_minutes"] = compute_eta(r, point, d.prep_minutes).eta_minutes   # ETA if ordered alone
        dishes.append(dv)
    return {"restaurant_id": r.id, "name": r.name, "city": r.city, "cuisines": r.cuisines, "rating": r.rating,
            "is_open": safety.is_open(r.opening_hours, r.accepting_orders, clock.now()),
            "opening_hours": r.opening_hours, "accepting_orders": r.accepting_orders,
            "eta_minutes": eta.eta_minutes, "distance_km": eta.distance_km,
            "untrusted_description": untrusted(r.description_untrusted),
            "applied_diet": diet, "applied_allergens": allergens,
            "delivery_fee_below_free_threshold": delivery_fee(0, eta.distance_km),
            "free_delivery_above": get_settings().free_delivery_above, "platform_fee": get_settings().platform_fee,
            "dish_count": len(dishes), "dishes": dishes}


OFFICIAL_RESTAURANTS = {f"R{i:03d}" for i in range(1, 121)}
OFFICIAL_DISH_COUNT = 3000


async def catalogue_status(s: AsyncSession) -> dict:
    """Is the database serving exactly the official dataset? Rows from an older dataset (or visible test fixtures)
    make it 'stale' until `python -m app.ingest --reset` is run."""
    rows = (await s.execute(select(Restaurant.id, Restaurant.is_fixture))).all()
    real = {rid for rid, fx in rows if not fx}
    fixtures = sum(1 for _, fx in rows if fx)
    dishes = (await s.execute(select(func.count()).select_from(Dish).join(Restaurant)
                              .where(Restaurant.is_fixture.is_(False)))).scalar_one()
    extra, missing = sorted(real - OFFICIAL_RESTAURANTS), sorted(OFFICIAL_RESTAURANTS - real)
    ok = not extra and not missing and dishes == OFFICIAL_DISH_COUNT
    return {"official": ok, "restaurants": len(real), "dishes": dishes, "extra_restaurants": len(extra),
            "missing_restaurants": len(missing), "fixtures_in_db": fixtures,
            "fixtures_visible": bool(fixtures and get_settings().include_fixtures),
            "fix": None if ok else "Run: python -m app.ingest --reset  (loads exactly the official dataset)"}
