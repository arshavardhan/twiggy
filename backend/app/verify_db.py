"""Check (and optionally fix) the database the app points at — e.g. your Neon database.

    python -m app.verify_db            # report only; exit code 1 if anything needs fixing
    python -m app.verify_db --fix      # alembic upgrade head + ingest --reset, then re-check

Uses TWIGGY_DATABASE_URL / DATABASE_URL like the app. Credentials are never printed.
"""
from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import func, select, text

BACKEND = Path(__file__).resolve().parents[1]


def _head_revision() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    return ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini"))).get_current_head()


async def check() -> dict:
    from app.config import get_settings
    from app.db import session_scope
    from app.models import Order, User
    from app.services.catalog import catalogue_status

    url = get_settings().database_url
    host = urlsplit(url.replace("+asyncpg", "")).hostname or "?"
    out: dict = {"host": host, "pooled": "-pooler" in host, "ok": False}
    async with session_scope() as s:
        out["server"] = (await s.execute(text("select version()"))).scalar().split(",")[0]
        try:
            out["db_revision"] = (await s.execute(text("select version_num from alembic_version"))).scalar()
        except Exception:  # noqa: BLE001 - no alembic table yet
            await s.rollback()
            out["db_revision"] = None
        out["head_revision"] = _head_revision()
        if out["db_revision"] == out["head_revision"]:
            out["catalogue"] = await catalogue_status(s)
            out["users"] = (await s.execute(select(func.count()).select_from(User))).scalar_one()
            out["orders"] = (await s.execute(select(func.count()).select_from(Order))).scalar_one()
    from app import db
    if db._engine is not None:        # each asyncio.run gets a fresh connection pool
        await db._engine.dispose()
        db._engine = None
    out["schema_ok"] = out["db_revision"] == out["head_revision"]
    out["ok"] = out["schema_ok"] and bool(out.get("catalogue", {}).get("official"))
    return out


def show(r: dict) -> None:
    mark = lambda b: "PASS" if b else "FAIL"  # noqa: E731
    print(f"Database host : {r['host']} ({'pooled' if r['pooled'] else 'direct'})")
    print(f"Server        : {r['server']}")
    print(f"[{mark(r['schema_ok'])}] schema       : at {r['db_revision'] or 'nothing'} (latest {r['head_revision']})")
    c = r.get("catalogue")
    if c:
        print(f"[{mark(c['official'])}] catalogue    : {c['restaurants']} restaurants, {c['dishes']} dishes, "
              f"{c['extra_restaurants']} not in the dataset, {c['missing_restaurants']} missing, "
              f"{c['fixtures_in_db']} test fixtures")
        print(f"       data         : {r['users']} users, {r['orders']} orders")
    print("RESULT: " + ("ready" if r["ok"] else "needs fixing -> run again with --fix"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fix", action="store_true", help="apply migrations and load exactly the official dataset")
    a = ap.parse_args()
    try:
        r = asyncio.run(check())
    except Exception as e:  # noqa: BLE001
        print(f"Cannot connect to the database: {type(e).__name__}: {str(e)[:200]}")
        print("Check TWIGGY_DATABASE_URL in .env (Neon: copy the connection string from the Neon dashboard).")
        raise SystemExit(2)
    show(r)
    if a.fix and not r["ok"]:
        print("\nFixing: alembic upgrade head ...")
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, check=True)
        print("Fixing: loading the official dataset (ingest --reset) ...")
        subprocess.run([sys.executable, "-m", "app.ingest", "--reset"], cwd=BACKEND, check=True,
                       stdout=subprocess.DEVNULL)
        print("Fixing: demo logins (seed_demo) ...")
        subprocess.run([sys.executable, "-m", "app.seed_demo"], cwd=BACKEND, check=True, stdout=subprocess.DEVNULL)
        print()
        r = asyncio.run(check())
        show(r)
    raise SystemExit(0 if r["ok"] else 1)


if __name__ == "__main__":
    main()
