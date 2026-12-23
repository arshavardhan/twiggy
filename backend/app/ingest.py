"""Dataset ingestion for the official Twiggy Genie dataset (data/restaurants.*, data/dishes.*).

Source ids (R001..R120, D0001..D3000) and every source value are kept as they are. The few fields the app needs
that the source does not carry are DERIVED deterministically and recorded as such (never presented as source data):

* opening_hours   parsed from `open_hours` ("10:00-23:00"; "18:00-02:00" crosses midnight)
* accepting_orders = `is_open` (a closed restaurant never takes orders, whatever its hours say)
* cuisine (dish)  = the restaurant's `cuisine`
* course          from the dish's base name ("Gulab Jamun (Large)" -> Dessert), see COURSES
* inferred_allergens  allergens the source does not track but the name makes certain (fish in "Fish Fry")

Idempotent: re-running upserts by source id. `--reset` first removes catalogue rows that are no longer in the
source (and, because carts/orders reference dishes, all carts, confirmations, group orders and orders), which is
what you want when switching datasets.

    python -m app.ingest                      # JSON (default)
    python -m app.ingest --format csv         # CSV (same data, allergens ';'-separated)
    python -m app.ingest --reset              # replace a catalogue loaded from another dataset
    python -m app.ingest --fixtures           # tests only: also load clearly-labelled security fixtures
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert

from app.db import session_scope
from app.models import Dish, Restaurant
from app.safety import TRACKED_ALLERGENS

DIETS = {"veg", "egg", "nonveg"}
SIZE_SUFFIX = re.compile(r"\s*\((?:Special|Combo|Regular|Large)\)$")

# base dish name -> course. Covers all 46 base names in the dataset; unknown names fall back to keyword rules.
COURSES: dict[str, str] = {
    **dict.fromkeys(["Idli Sambar", "Medu Vada", "Rava Upma", "Masala Dosa", "Mysore Masala Dosa", "Aloo Paratha"],
                    "Breakfast"),
    **dict.fromkeys(["Butter Chicken", "Chettinad Chicken", "Dal Makhani", "Kadai Paneer", "Paneer Butter Masala",
                     "Rogan Josh", "Prawn Curry", "Crab Masala", "Chole Bhature", "Chilli Paneer", "Kung Pao Chicken",
                     "Veg Manchurian", "Veg Thali (Coastal)"], "Main Course"),
    **dict.fromkeys(["Hyderabadi Chicken Biryani", "Veg Dum Biryani", "Egg Biryani", "Paneer Biryani",
                     "Mutton Biryani", "Jeera Rice", "Lemon Rice", "Egg Fried Rice", "Schezwan Fried Rice",
                     "Veg Hakka Noodles", "Millet Khichdi"], "Rice & Noodles"),
    **dict.fromkeys(["Pav Bhaji", "Bhel Puri", "Vada Pav", "Dabeli", "Pani Puri", "Chicken Kathi Roll", "Fish Fry",
                     "Sprouts Chaat"], "Snack"),
    **dict.fromkeys(["Grilled Chicken Bowl", "Paneer Tikka Salad", "Quinoa Salad"], "Healthy Bowl"),
    **dict.fromkeys(["Gulab Jamun", "Rasmalai", "Fruit Custard", "Chocolate Brownie", "Peanut Chikki"], "Dessert"),
}
COURSE_KEYWORDS = [(r"biryani|rice|noodle|khichdi|pulao", "Rice & Noodles"), (r"dosa|idli|upma|vada|paratha|poha",
                   "Breakfast"), (r"jamun|rasmalai|custard|brownie|chikki|kheer|halwa|cake|ice cream", "Dessert"),
                   (r"salad|bowl", "Healthy Bowl"), (r"chaat|puri|pav|roll|fry|tikki|samosa", "Snack")]
INFERRED = [("fish", re.compile(r"\b(fish|pomfret|surmai|bangda|rawas|basa|tuna|salmon)\b", re.I))]


def base_name(name: str) -> str:
    return SIZE_SUFFIX.sub("", name.strip())


def course_for(name: str) -> str:
    b = base_name(name)
    if b in COURSES:
        return COURSES[b]
    for rx, course in COURSE_KEYWORDS:
        if re.search(rx, b, re.I):
            return course
    return "Main Course"


def infer_allergens(name: str, tracked: list[str] | None) -> list[str]:
    return sorted({a for a, rx in INFERRED if rx.search(name) and a not in (tracked or [])})


def parse_hours(v: str) -> list[list[str]]:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*", v or "")
    if not m:
        raise ValueError(f"bad open_hours '{v}' (expected HH:MM-HH:MM)")
    if not (int(m[1]) <= 24 and int(m[3]) <= 24 and int(m[2]) < 60 and int(m[4]) < 60):
        raise ValueError(f"bad open_hours '{v}'")
    return [[f"{int(m[1]):02d}:{m[2]}", f"{int(m[3]):02d}:{m[4]}"]]


def _bool(v: Any) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in ("true", "1", "yes")
    return bool(v)


class RestaurantIn(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=200)
    city: str = Field(min_length=1, max_length=80)
    cuisine: str = Field(min_length=1, max_length=60)
    description: str = ""
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    rating: float | None = Field(default=None, ge=0, le=5)
    open_hours: str
    is_open: bool
    price_band: int | None = Field(default=None, ge=1, le=4)
    is_fixture: bool = False

    @field_validator("is_open", "is_fixture", mode="before")
    @classmethod
    def _bools(cls, v):
        return _bool(v)

    @field_validator("open_hours")
    @classmethod
    def _hours(cls, v):
        parse_hours(v)
        return v


class DishIn(BaseModel):
    id: str = Field(min_length=1, max_length=60)
    restaurant_id: str
    name: str = Field(min_length=1, max_length=200)
    veg_type: str | None = None
    jain_friendly: bool | None = None
    spice_level: int | None = None
    allergens: list[str] | None = None
    price: int = Field(gt=0)
    prep_minutes: int = Field(default=15, ge=1, le=180)
    rating: float | None = Field(default=None, ge=0, le=5)

    @field_validator("veg_type", mode="before")
    @classmethod
    def _diet(cls, v):
        v = str(v).strip().lower().replace("-", "").replace(" ", "") if v not in (None, "") else None
        return v if v in DIETS else None  # missing/invalid -> unknown (blocked for restricted diets)

    @field_validator("spice_level", mode="before")
    @classmethod
    def _spice(cls, v):
        try:
            iv = int(v)
        except (TypeError, ValueError):
            return None
        return iv if 0 <= iv <= 5 else None

    @field_validator("allergens", mode="before")
    @classmethod
    def _allergens(cls, v):
        if v is None:
            return None
        if isinstance(v, str):
            v = [x for x in v.split(";") if x.strip()]
        return sorted({a.strip().lower() for a in v if a and a.strip()})

    @field_validator("jain_friendly", mode="before")
    @classmethod
    def _jain(cls, v):
        if v in (None, "", "None", "null"):
            return None
        return _bool(v)


def _read_csv(path: Path) -> list[dict]:
    return [{k: (v if v != "" or k == "allergens" else None) for k, v in r.items()}
            for r in csv.DictReader(path.open(encoding="utf-8"))]


def load_records(data_dir: Path, fmt: str, fixtures: bool) -> tuple[list[dict], list[dict]]:
    if fmt == "csv":
        rs, ds = _read_csv(data_dir / "restaurants.csv"), _read_csv(data_dir / "dishes.csv")
    else:
        rs = json.loads((data_dir / "restaurants.json").read_text("utf-8"))
        ds = json.loads((data_dir / "dishes.json").read_text("utf-8"))
    if fixtures:
        fx = json.loads((data_dir / "fixtures" / "security_fixtures.json").read_text("utf-8"))
        rs += [dict(r, is_fixture=True) for r in fx["restaurants"]]
        ds += fx["dishes"]
    return rs, ds


async def ingest(data_dir: Path, fmt: str = "json", fixtures: bool = False, reset: bool = False) -> dict[str, Any]:
    rs_raw, ds_raw = load_records(data_dir, fmt, fixtures)
    report: dict[str, Any] = {"restaurants_read": len(rs_raw), "dishes_read": len(ds_raw), "rejected": [],
                              "duplicates": 0, "unknown_allergen_tags": {}, "derived": {"inferred_allergens": {}}}
    rest_rows: dict[str, dict] = {}
    for raw in rs_raw:
        try:
            r = RestaurantIn.model_validate(raw)
        except ValidationError as e:
            report["rejected"].append({"type": "restaurant", "id": raw.get("id"), "error": str(e)[:300]})
            continue
        if r.id in rest_rows:
            report["duplicates"] += 1
        rest_rows[r.id] = {
            "id": r.id, "name": r.name.strip(), "city": r.city.strip(), "locality": "", "address": "",
            "latitude": r.lat, "longitude": r.lng, "cuisines": [r.cuisine.strip()], "rating": r.rating,
            "rating_votes": 0, "cost_for_two": 0, "price_band": r.price_band, "opening_hours": parse_hours(r.open_hours),
            "accepting_orders": r.is_open, "description_untrusted": r.description, "is_fixture": r.is_fixture,
            "raw": raw}
    dish_rows: dict[str, dict] = {}
    for raw in ds_raw:
        try:
            d = DishIn.model_validate(raw)
        except ValidationError as e:
            report["rejected"].append({"type": "dish", "id": raw.get("id"), "error": str(e)[:300]})
            continue
        rest = rest_rows.get(d.restaurant_id)
        if rest is None:
            report["rejected"].append({"type": "dish", "id": d.id, "error": "unknown restaurant_id"})
            continue
        allergens = d.allergens
        if allergens is not None:
            unknown = [a for a in allergens if a not in TRACKED_ALLERGENS]
            for a in unknown:
                report["unknown_allergen_tags"][a] = report["unknown_allergen_tags"].get(a, 0) + 1
            # an unrecognised tag means we cannot fully interpret the metadata -> unknown (unsafe) for allergic users
            if unknown:
                allergens = None
        inferred = infer_allergens(d.name, allergens)
        for a in inferred:
            report["derived"]["inferred_allergens"][a] = report["derived"]["inferred_allergens"].get(a, 0) + 1
        if d.id in dish_rows:
            report["duplicates"] += 1
        diet = d.veg_type or "unknown"
        dish_rows[d.id] = {
            "id": d.id, "restaurant_id": d.restaurant_id, "name": d.name.strip(), "description_untrusted": "",
            "cuisine": rest["cuisines"][0], "course": course_for(d.name), "price": d.price, "diet": diet,
            "jain_friendly": d.jain_friendly if diet != "unknown" else None, "spice_level": d.spice_level,
            "allergens": allergens, "inferred_allergens": inferred, "ingredients": [],
            "prep_minutes": d.prep_minutes, "rating": d.rating, "available": True, "raw": raw}
    async with session_scope() as s:
        if reset:
            keep_r, keep_d = list(rest_rows), list(dish_rows)
            stale = (await s.execute(select(func.count()).select_from(Dish).where(Dish.id.not_in(keep_d)))).scalar_one()
            if stale:
                # carts/orders point at dishes that are about to disappear: clear transactional data first
                await s.execute(text("TRUNCATE group_items, group_orders, cart_items, carts, confirmations, "
                                     "order_status_history, orders RESTART IDENTITY CASCADE"))
            await s.execute(delete(Dish).where(Dish.id.not_in(keep_d)))
            await s.execute(delete(Restaurant).where(Restaurant.id.not_in(keep_r)))
            report["reset_removed_dishes"] = stale
        for chunk in _chunks(list(rest_rows.values()), 200):
            stmt = insert(Restaurant).values(chunk)
            stmt = stmt.on_conflict_do_update(index_elements=[Restaurant.id],
                                              set_={c: stmt.excluded[c] for c in chunk[0] if c != "id"})
            await s.execute(stmt)
        for chunk in _chunks(list(dish_rows.values()), 500):
            stmt = insert(Dish).values(chunk)
            stmt = stmt.on_conflict_do_update(index_elements=[Dish.id],
                                              set_={c: stmt.excluded[c] for c in chunk[0] if c != "id"})
            await s.execute(stmt)
    async with session_scope() as s:
        report["db_restaurants"] = (await s.execute(select(func.count()).select_from(Restaurant)
                                                    .where(Restaurant.is_fixture.is_(False)))).scalar_one()
        report["db_dishes"] = (await s.execute(select(func.count()).select_from(Dish).join(Restaurant)
                                               .where(Restaurant.is_fixture.is_(False)))).scalar_one()
        report["db_fixture_restaurants"] = (await s.execute(select(func.count()).select_from(Restaurant)
                                                            .where(Restaurant.is_fixture.is_(True)))).scalar_one()
    report["upserted_restaurants"] = len(rest_rows)
    report["upserted_dishes"] = len(dish_rows)
    return report


def _chunks(xs: list, n: int):
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(Path(__file__).resolve().parents[2] / "data"))
    ap.add_argument("--format", choices=["json", "csv"], default="json")
    ap.add_argument("--reset", action="store_true",
                    help="remove catalogue rows not in the source (clears carts/orders if any dish disappears)")
    ap.add_argument("--fixtures", action="store_true", help="tests only: also load security test fixtures")
    ap.add_argument("--expect-restaurants", type=int, default=120)
    ap.add_argument("--expect-dishes", type=int, default=3000)
    a = ap.parse_args()
    rep = asyncio.run(ingest(Path(a.data), a.format, a.fixtures, a.reset))
    rep["rejected_count"] = len(rep["rejected"])
    rep["rejected"] = rep["rejected"][:20]
    print(json.dumps(rep, indent=2))
    ok = rep["db_restaurants"] == a.expect_restaurants and rep["db_dishes"] == a.expect_dishes
    print("COUNT CHECK:", "OK" if ok else f"MISMATCH (expected {a.expect_restaurants}/{a.expect_dishes}; "
                                          f"use --reset to drop rows from an older dataset)")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
