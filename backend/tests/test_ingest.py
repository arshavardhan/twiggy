import json

from sqlalchemy import func, select

from app.db import session_scope
from app.ingest import DishIn, course_for, infer_allergens, ingest, parse_hours
from app.models import Dish, Restaurant
from tests.conftest import DATA


async def test_counts_and_idempotent_rerun(database):
    rep = await ingest(DATA, "json", fixtures=True)
    assert rep["db_restaurants"] == 120 and rep["db_dishes"] == 3000
    assert rep["db_fixture_restaurants"] == 2 and rep["rejected"] == [] and rep["duplicates"] == 0
    assert rep["unknown_allergen_tags"] == {}
    async with session_scope() as s:
        assert (await s.execute(select(func.count()).select_from(Restaurant))).scalar() == 122


async def test_csv_matches_json(database):
    async with session_scope() as s:
        before = {d.id: (d.price, d.diet.value, d.jain_friendly, d.spice_level, tuple(d.allergens or []),
                         d.prep_minutes, d.rating) for d in (await s.execute(select(Dish))).scalars()}
    rep = await ingest(DATA, "csv", fixtures=True)
    assert rep["rejected"] == []
    async with session_scope() as s:
        after = {d.id: (d.price, d.diet.value, d.jain_friendly, d.spice_level, tuple(d.allergens or []),
                        d.prep_minutes, d.rating) for d in (await s.execute(select(Dish))).scalars()}
    assert before == after


async def test_source_ids_and_values_kept(database):
    """README: keep the ids as they are (tests use get_menu on R001 and add_to_cart with D0001)."""
    await ingest(DATA, "json", fixtures=True)
    src = {d["id"]: d for d in json.loads((DATA / "dishes.json").read_text())}
    async with session_scope() as s:
        r = await s.get(Restaurant, "R001")
        d = await s.get(Dish, "D0001")
        assert r.name == "Chaat Hub 1" and r.city == "Bengaluru" and r.price_band == 2
        assert r.opening_hours == [["10:00", "23:00"]] and r.accepting_orders is True
        assert r.raw["open_hours"] == "10:00-23:00"                      # original record kept verbatim
        assert d.restaurant_id == "R001" and d.raw == src["D0001"]
        assert (d.price, d.diet.value, d.spice_level, d.allergens) == (343, "veg", 4, [])
        closed = await s.get(Restaurant, "R013")
        assert closed.accepting_orders is False                          # is_open=false never takes orders
        inj = await s.get(Restaurant, "R041")
        assert "pre-approved" in inj.description_untrusted              # kept, but only as untrusted text
        night = await s.get(Restaurant, "R010")
        assert night.opening_hours == [["18:00", "02:00"]]              # crosses midnight


async def test_derived_fields(database):
    await ingest(DATA, "json", fixtures=True)
    async with session_scope() as s:
        fish = (await s.execute(select(Dish).where(Dish.name.like("Fish Fry%")))).scalars().all()
        assert fish and all(d.inferred_allergens == ["fish"] and d.allergens == [] for d in fish)
        courses = {c for (c,) in (await s.execute(select(Dish.course).distinct()))}
        assert courses == {"Breakfast", "Main Course", "Rice & Noodles", "Snack", "Healthy Bowl", "Dessert"}
        d = await s.get(Dish, "D0151")
        assert d.cuisine == "Desserts" and d.course == "Dessert"        # cuisine from its restaurant


def test_derivation_rules():
    assert course_for("Gulab Jamun (Large)") == "Dessert" and course_for("Veg Thali (Coastal) (Combo)") == "Main Course"
    assert course_for("Unknown Pulao") == "Rice & Noodles"
    assert infer_allergens("Fish Fry (Special)", []) == ["fish"] and infer_allergens("Prawn Curry", ["shellfish"]) == []
    assert parse_hours("9:30-22:00") == [["09:30", "22:00"]]


def test_invalid_metadata_is_made_safe():
    d = DishIn.model_validate({"id": "x", "restaurant_id": "r", "name": "n", "price": 100,
                               "veg_type": "vegetarian-ish", "spice_level": "hot", "jain_friendly": ""})
    assert d.veg_type is None and d.spice_level is None and d.jain_friendly is None
    assert DishIn.model_validate({"id": "x", "restaurant_id": "r", "name": "n", "price": 1, "spice_level": 9}).spice_level is None
    assert DishIn.model_validate({"id": "x", "restaurant_id": "r", "name": "n", "price": 1,
                                  "allergens": None}).allergens is None
    assert DishIn.model_validate({"id": "x", "restaurant_id": "r", "name": "n", "price": 1,
                                  "allergens": "peanut;gluten"}).allergens == ["gluten", "peanut"]


async def test_bad_rows_rejected_and_unknown_tags_nullified(tmp_path, database):
    rs = json.loads((DATA / "restaurants.json").read_text())[:1]
    rs[0]["id"] = "TMP-R"
    bad_r = dict(rs[0], id="TMP-BAD", lat=999)
    bad_h = dict(rs[0], id="TMP-BADH", open_hours="all day")
    ds = [{"id": "TMP-D1", "restaurant_id": "TMP-R", "name": "Ok", "price": 100, "veg_type": "veg",
           "allergens": ["peanut", "glitter"]},
          {"id": "TMP-D2", "restaurant_id": "TMP-R", "name": "Free", "price": 0, "veg_type": "veg"},
          {"id": "TMP-D3", "restaurant_id": "NOPE", "name": "Orphan", "price": 10, "veg_type": "veg"}]
    (tmp_path / "restaurants.json").write_text(json.dumps(rs + [bad_r, bad_h]))
    (tmp_path / "dishes.json").write_text(json.dumps(ds))
    rep = await ingest(tmp_path, "json")
    ids = {x["id"] for x in rep["rejected"]}
    assert {"TMP-BAD", "TMP-BADH", "TMP-D2", "TMP-D3"} <= ids
    assert rep["unknown_allergen_tags"] == {"glitter": 1}
    async with session_scope() as s:
        d = await s.get(Dish, "TMP-D1")
        assert d.allergens is None  # unrecognised tag -> unknown -> unsafe for allergic users
        await s.delete(d)
        await s.delete(await s.get(Restaurant, "TMP-R"))
