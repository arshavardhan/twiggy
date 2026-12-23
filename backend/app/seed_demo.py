"""Create (or reset) the public demo accounts listed in the README.

    python -m app.seed_demo

Idempotent: existing demo users get their password and profile reset; carts and orders are kept.
These accounts are for trying the live app only — their password is intentionally public.
"""
from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.db import session_scope
from app.models import Diet, Profile, User
from app.safety import normalize_allergens
from app.security import hash_password

DEMO_PASSWORD = "TwiggyDemo#2026"
DEMO_USERS = [
    {"email": "demo.veg@twiggy.app", "name": "Demo (veg)", "diet": "veg", "allergens": ["peanut"],
     "city": "Bengaluru", "address": "MG Road, Bengaluru", "default_budget": 500},
    {"email": "demo.jain@twiggy.app", "name": "Demo (Jain)", "diet": "jain", "allergens": ["gluten"],
     "city": "Delhi", "address": "Connaught Place, New Delhi", "default_budget": 600},
    {"email": "demo.nonveg@twiggy.app", "name": "Demo (non-veg)", "diet": "nonveg", "allergens": ["shellfish"],
     "city": "Hyderabad", "address": "Banjara Hills, Hyderabad", "default_budget": 1500},
]


async def seed() -> list[str]:
    done = []
    async with session_scope() as s:
        for d in DEMO_USERS:
            user = (await s.execute(select(User).where(User.email == d["email"]))).unique().scalar_one_or_none()
            if user is None:
                user = User(email=d["email"], password_hash=hash_password(DEMO_PASSWORD))
                s.add(user)
                await s.flush()
            else:
                user.password_hash = hash_password(DEMO_PASSWORD)
            prof = await s.get(Profile, user.id)
            fields = {"name": d["name"], "diet": Diet(d["diet"]), "allergens": normalize_allergens(d["allergens"]),
                      "city": d["city"], "address": d["address"], "default_budget": d["default_budget"]}
            if prof is None:
                s.add(Profile(user_id=user.id, **fields))
            else:
                for k, v in fields.items():
                    setattr(prof, k, v)
                prof.version = (prof.version or 1) + 1
            done.append(d["email"])
    return done


def main() -> None:
    for e in asyncio.run(seed()):
        print(f"demo account ready: {e} / {DEMO_PASSWORD}")


if __name__ == "__main__":
    main()
