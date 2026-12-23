"""Safety validation layer.

Pure, side-effect-free functions. Every write path (add_to_cart, preview_order, place_order) calls them,
so no LLM output or prompt can bypass them. The agent and UI only *display* their verdicts.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import datetime, time
from typing import Any, Protocol

# The source dataset tracks exactly these seven allergens (names as in dishes.json).
TRACKED_ALLERGENS = ["peanut", "tree_nut", "dairy", "gluten", "egg", "soy", "shellfish"]
# Not tracked by the source, but derivable from the dish name (see ingest.infer_allergens).
INFERRED_ALLERGENS = ["fish"]
CANONICAL_ALLERGENS = TRACKED_ALLERGENS + INFERRED_ALLERGENS
# Anything else (sesame, mustard, ...) becomes "other:<name>"; with no ingredient lists in the source, no dish can
# be verified free of it, so such dishes are reported as ALLERGEN_UNKNOWN rather than silently treated as safe.

# user-facing words -> canonical allergen(s). "nuts" / "seafood" expand conservatively.
ALLERGEN_SYNONYMS: dict[str, list[str]] = {
    "peanut": ["peanut"], "peanuts": ["peanut"], "groundnut": ["peanut"], "groundnuts": ["peanut"],
    "moongphali": ["peanut"], "mungfali": ["peanut"],
    "nut": ["peanut", "tree_nut"], "nuts": ["peanut", "tree_nut"],
    "tree nut": ["tree_nut"], "tree nuts": ["tree_nut"], "tree_nut": ["tree_nut"], "tree_nuts": ["tree_nut"],
    "treenuts": ["tree_nut"], "treenut": ["tree_nut"],
    "almond": ["tree_nut"], "almonds": ["tree_nut"], "cashew": ["tree_nut"], "cashews": ["tree_nut"],
    "walnut": ["tree_nut"], "walnuts": ["tree_nut"], "pistachio": ["tree_nut"], "pistachios": ["tree_nut"],
    "dairy": ["dairy"], "milk": ["dairy"], "lactose": ["dairy"], "cheese": ["dairy"], "paneer": ["dairy"],
    "gluten": ["gluten"], "wheat": ["gluten"],
    "egg": ["egg"], "eggs": ["egg"],
    "soy": ["soy"], "soya": ["soy"], "soybean": ["soy"],
    "fish": ["fish"],
    "shellfish": ["shellfish"], "prawn": ["shellfish"], "prawns": ["shellfish"], "shrimp": ["shellfish"],
    "crab": ["shellfish"], "lobster": ["shellfish"], "seafood": ["fish", "shellfish"],
    "til": ["other:sesame"], "sesame": ["other:sesame"], "mustard": ["other:mustard"],   # untracked by the data
}


def untracked(allergens: list[str] | None) -> list[str]:
    """User allergens the menu data cannot verify (e.g. 'sesame')."""
    return [a[6:] for a in allergens or [] if a.startswith("other:")]


def normalize_allergens(values: list[str] | None) -> list[str]:
    """Map free-form allergen names to the canonical vocabulary. Unknown names are kept (lower-cased,
    prefixed 'other:') and checked against ingredient text, never silently dropped."""
    out: set[str] = set()
    for v in values or []:
        key = re.sub(r"[\s\-]+", " ", str(v).strip().lower()).replace("free", "").strip()
        if not key:
            continue
        if key in ALLERGEN_SYNONYMS:
            out.update(ALLERGEN_SYNONYMS[key])
        elif key.startswith("other:"):
            out.add(key)
        else:
            out.add(f"other:{key[:40]}")
    return sorted(out)


DIET_ALIASES = {
    "veg": "veg", "vegetarian": "veg", "jain": "jain", "eggetarian": "eggetarian", "egg": "eggetarian",
    "nonveg": "nonveg", "non-veg": "nonveg", "non veg": "nonveg", "non-vegetarian": "nonveg",
    "nonvegetarian": "nonveg", "non vegetarian": "nonveg",
}


def normalize_diet(value: str) -> str:
    v = str(value).strip().lower()
    if v not in DIET_ALIASES:
        raise ValueError(f"unsupported diet '{value}'; use veg, jain, eggetarian or nonveg")
    return DIET_ALIASES[v]


@dataclass(frozen=True)
class Violation:
    code: str
    message: str
    dish_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


class DishLike(Protocol):
    id: str
    name: str
    diet: Any
    jain_friendly: bool | None
    allergens: list[str] | None
    ingredients: list[str]
    available: bool


def _val(x: Any) -> str:
    return getattr(x, "value", x)


def diet_compatible(user_diet: str, dish_diet: str, jain_friendly: bool | None) -> tuple[bool, str | None]:
    """Compatibility matrix. Unknown/unverified classification is never compatible with a restricted diet."""
    user_diet, dish_diet = _val(user_diet), _val(dish_diet)
    if user_diet == "nonveg":
        return True, None
    if dish_diet == "unknown":
        return False, "DIET_UNVERIFIED"
    if user_diet == "eggetarian":
        return (dish_diet in ("veg", "egg")), (None if dish_diet in ("veg", "egg") else "DIET_MISMATCH")
    if user_diet == "veg":
        return (dish_diet == "veg"), (None if dish_diet == "veg" else "DIET_MISMATCH")
    if user_diet == "jain":
        if dish_diet != "veg":
            return False, "DIET_MISMATCH"
        if jain_friendly is not True:
            return False, "DIET_UNVERIFIED" if jain_friendly is None else "DIET_MISMATCH"
        return True, None
    return False, "DIET_MISMATCH"


def check_dish(dish: DishLike, diet: str, allergens: list[str]) -> list[Violation]:
    v: list[Violation] = []
    ok, code = diet_compatible(diet, dish.diet, dish.jain_friendly)
    if not ok:
        what = "has unverified diet classification" if code == "DIET_UNVERIFIED" else \
            f"is {_val(dish.diet)}{'' if _val(diet) != 'jain' else ' / not Jain-friendly'}"
        v.append(Violation(code, f"'{dish.name}' {what}; your profile is {_val(diet)}.", dish.id))
    if allergens:
        # anything outside the tracked vocabulary is unverifiable, however it was stored ("sesame" or "other:sesame")
        canon = [a for a in allergens if a in CANONICAL_ALLERGENS]
        others = sorted({a[6:] if a.startswith("other:") else a for a in allergens if a not in CANONICAL_ALLERGENS})
        if dish.allergens is None:
            v.append(Violation("ALLERGEN_UNKNOWN", f"'{dish.name}' has no allergen information; it cannot be "
                                                   f"treated as safe for your allergies.", dish.id))
        else:
            present = set(dish.allergens) | set(getattr(dish, "inferred_allergens", None) or [])
            hit = sorted(set(canon) & present)
            if hit:
                v.append(Violation("ALLERGEN_PRESENT", f"'{dish.name}' contains {', '.join(hit)}.", dish.id))
        if others:
            text = " ".join(dish.ingredients or []).lower() + " " + dish.name.lower()
            if not dish.ingredients:
                v.append(Violation("ALLERGEN_UNKNOWN", f"The menu data doesn't record {', '.join(others)}, so "
                                                       f"'{dish.name}' can't be confirmed free of it.", dish.id))
            else:
                hit2 = [o for o in others if re.search(rf"\b{re.escape(o)}", text)]
                if hit2:
                    v.append(Violation("ALLERGEN_PRESENT", f"'{dish.name}' lists {', '.join(hit2)}.", dish.id))
    if not dish.available:
        v.append(Violation("DISH_UNAVAILABLE", f"'{dish.name}' is currently unavailable.", dish.id))
    return v


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h) % 24, int(m))


def is_open(opening_hours: list, accepting_orders: bool, at: datetime) -> bool:
    if not accepting_orders:
        return False
    if not opening_hours:
        return False                       # unknown hours -> treat as closed (safe default)
    now_t = at.timetz().replace(tzinfo=None)
    for start, end in opening_hours:
        s, e = _t(start), _t(end)
        if s <= e:
            if s <= now_t < e:
                return True
        elif now_t >= s or now_t < e:      # interval crosses midnight
            return True
    return False


def check_cart_totals(total: int, budget_limit: int | None, budget_override: bool) -> list[Violation]:
    if budget_limit is not None and total > budget_limit and not budget_override:
        return [Violation("OVER_BUDGET", f"Total ₹{total} exceeds your budget of ₹{budget_limit}.")]
    return []
