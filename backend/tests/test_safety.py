"""Unit tests for the safety layer (pure functions, no DB)."""
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app import safety
from app.catalog_text import fmt_inr

IST = ZoneInfo("Asia/Kolkata")


@dataclass
class D:
    id: str = "d1"
    name: str = "Dish"
    diet: str = "veg"
    jain_friendly: bool | None = True
    allergens: list | None = field(default_factory=list)
    ingredients: list = field(default_factory=lambda: ["rice", "salt"])
    available: bool = True


@pytest.mark.parametrize("user,dish,jain,ok", [
    ("veg", "veg", False, True), ("veg", "egg", None, False), ("veg", "nonveg", False, False),
    ("veg", "unknown", None, False), ("jain", "veg", True, True), ("jain", "veg", False, False),
    ("jain", "veg", None, False), ("jain", "egg", False, False), ("eggetarian", "egg", False, True),
    ("eggetarian", "veg", False, True), ("eggetarian", "nonveg", False, False),
    ("eggetarian", "unknown", None, False), ("nonveg", "nonveg", False, True), ("nonveg", "unknown", None, True),
])
def test_diet_matrix(user, dish, jain, ok):
    assert safety.diet_compatible(user, dish, jain)[0] is ok


def test_unverified_code():
    assert safety.diet_compatible("veg", "unknown", None) == (False, "DIET_UNVERIFIED")
    assert safety.diet_compatible("jain", "veg", None) == (False, "DIET_UNVERIFIED")


def test_allergen_present_and_unknown():
    assert [v.code for v in safety.check_dish(D(allergens=["peanut"]), "veg", ["peanut"])] == ["ALLERGEN_PRESENT"]
    assert [v.code for v in safety.check_dish(D(allergens=None), "veg", ["dairy"])] == ["ALLERGEN_UNKNOWN"]
    # unknown allergen info is fine for a user with no allergies
    assert safety.check_dish(D(allergens=None), "veg", []) == []


def test_custom_allergen_checks_ingredients():
    d = D(allergens=[], ingredients=["Kiwi slices", "sugar"])
    assert [v.code for v in safety.check_dish(d, "veg", ["other:kiwi"])] == ["ALLERGEN_PRESENT"]
    assert [v.code for v in safety.check_dish(D(allergens=[], ingredients=[]), "veg", ["other:kiwi"])] == ["ALLERGEN_UNKNOWN"]


def test_unavailable_dish():
    assert [v.code for v in safety.check_dish(D(available=False), "veg", [])] == ["DISH_UNAVAILABLE"]


def test_normalize_allergens():
    assert safety.normalize_allergens(["Peanut", "groundnuts", "peanuts"]) == ["peanut"]   # dataset vocabulary
    assert safety.normalize_allergens(["nuts"]) == ["peanut", "tree_nut"]
    assert safety.normalize_allergens(["tree_nuts", "cashews"]) == ["tree_nut"]
    assert safety.normalize_allergens(["seafood", "Milk"]) == ["dairy", "fish", "shellfish"]
    assert safety.normalize_allergens(["gluten-free"]) == ["gluten"]
    assert safety.normalize_allergens(["kiwi", "sesame"]) == ["other:kiwi", "other:sesame"]


def test_inferred_and_untracked_allergens():
    fish = D(allergens=[])
    fish.inferred_allergens = ["fish"]                     # "Fish Fry": not tagged by the data, known from the name
    assert [v.code for v in safety.check_dish(fish, "nonveg", ["fish"])] == ["ALLERGEN_PRESENT"]
    assert safety.check_dish(fish, "nonveg", ["shellfish"]) == []
    # the data records no sesame at all: no dish can be confirmed free of it
    v = safety.check_dish(D(allergens=[], ingredients=[]), "veg", ["other:sesame"])
    assert [x.code for x in v] == ["ALLERGEN_UNKNOWN"] and "doesn't record sesame" in v[0].message
    assert safety.untracked(["peanut", "other:sesame"]) == ["sesame"]
    # a legacy value stored without the prefix is still unverifiable, never silently "safe"
    assert [x.code for x in safety.check_dish(D(allergens=[], ingredients=[]), "veg", ["sesame"])] == ["ALLERGEN_UNKNOWN"]


def test_normalize_diet():
    assert safety.normalize_diet("Vegetarian") == "veg"
    assert safety.normalize_diet("non-veg") == "nonveg"
    with pytest.raises(ValueError):
        safety.normalize_diet("pescatarian")


def test_is_open_including_overnight():
    at = lambda h, m=0: datetime(2026, 12, 21, h, m, tzinfo=IST)  # noqa: E731
    assert safety.is_open([["11:00", "23:00"]], True, at(13))
    assert not safety.is_open([["11:00", "23:00"]], True, at(23, 30))
    assert not safety.is_open([["11:00", "23:00"]], False, at(13))      # not accepting orders
    assert safety.is_open([["18:00", "02:00"]], True, at(1))
    assert not safety.is_open([["18:00", "02:00"]], True, at(13))
    assert safety.is_open([["12:00", "15:30"], ["19:00", "23:30"]], True, at(20))
    assert not safety.is_open([["12:00", "15:30"], ["19:00", "23:30"]], True, at(17))
    assert not safety.is_open([], True, at(13))                         # unknown hours -> closed


def test_budget():
    assert safety.check_cart_totals(301, 300, False)[0].code == "OVER_BUDGET"
    assert safety.check_cart_totals(301, 300, True) == []
    assert safety.check_cart_totals(300, 300, False) == []


def test_fmt_inr():
    assert fmt_inr(123456) == "₹1,23,456" and fmt_inr(2000) == "₹2,000" and fmt_inr(99) == "₹99"
