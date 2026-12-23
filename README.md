# Twiggy Genie

An AI food-ordering assistant for Twiggy (6 cities, 120 restaurants, 3,000 dishes). The Twiggy catalogue, cart and
orders are exposed as **MCP tools**, so any MCP client (Claude Desktop, Cursor, MCP Inspector) can order food. **Genie**,
Twiggy's own web agent, uses the same tools. Allergies, diet, budget and the "confirm before ordering" rule are
enforced in backend code, not just in prompts.

- **Live app:** https://&lt;your-app&gt;.vercel.app  ← replace after deploying
- **MCP endpoint:** `https://<your-app>.vercel.app/mcp` (Streamable HTTP, Bearer token)
- **Architecture:** [ARCHITECTURE.md](ARCHITECTURE.md)

**Stack:** FastAPI · PostgreSQL (Neon) · SQLAlchemy + Alembic · official MCP Python SDK · LangGraph + Gemini (with a
rule-based fallback) · React + TypeScript + Vite + Tailwind · deployed on Vercel.

---

## Test logins

| Account | Password | Profile |
|---|---|---|
| `demo.veg@twiggy.app` | `TwiggyDemo#2026` | Veg, peanut allergy, Bengaluru, budget ₹500 |
| `demo.jain@twiggy.app` | `TwiggyDemo#2026` | Jain, gluten allergy, Delhi, budget ₹600 |
| `demo.nonveg@twiggy.app` | `TwiggyDemo#2026` | Non-veg, shellfish allergy, Hyderabad, budget ₹1,500 |

These are public demo accounts. You can also sign up with any email.

**Test token (for MCP and automated tests).** This creates a fresh user with the given profile:

```bash
curl -X POST https://<your-app>.vercel.app/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
# -> {"token":"tg_..."}
```

`diet` is one of `veg`, `jain`, `eggetarian`, `nonveg`. Use the token as `Authorization: Bearer tg_...` on `/mcp`.

**Try in Genie:** "Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian" (as
`demo.veg`), then "make it two", "swap it for something less spicy", and "yes, place the order".

---

## Feature status

| | Requirement | Status |
|---|---|---|
| M1 | Sign up / log in; profile with address, diet, allergens, default budget; per-user carts and orders | ✅ Done |
| M2 | Search filters (cuisine, veg, price, rating, ETA = prep + distance-based travel), menus, carts, order lifecycle via simulator, closed restaurants blocked | ✅ Done |
| M3 | MCP server: 8 required tools with typed schemas, per-user Bearer auth, `place_order` needs a valid unexpired confirmation id | ✅ Done (tested with the MCP SDK client and MCP Inspector) |
| M4 | Genie: multi-turn edits, one clarifying question when ambiguous, cart preview and "yes" before ordering | ✅ Done |
| M5 | Guardrails in code: allergens, diet, re-confirm above ₹2,000, ignore injected restaurant text | ✅ Done |
| M6 | Eval script over the sample intents with success, violations, tool calls, latency, cost | ✅ All 40 intents |
| G1 | Streaming replies with a readable tool-call trace | ✅ Done (plain-language steps for users; open the app with `?debug=1` to see MCP tool names and timings) |
| G2 | Preference memory from past orders | ❌ Not built |
| G3 | Live order tracking over SSE | ⚠️ Live on the order page; not pushed into the chat |
| Bonus | Voice ordering (speech in and out, browser Web Speech API) | ✅ Done |
| Bonus | Hinglish ("300 ke andar kuch teekha", "haan, order kar do") | ✅ Done |
| Bonus | Group orders from a shared link; each friend's diet and allergies are checked | ✅ Done |
| Bonus | Suggestions by time of day and weather (Open-Meteo) | ✅ Done |
| Extra | One order from several restaurants (each delivers separately) | ✅ Done |

---

## Run locally

**Needs:** Python 3.12+, Node 20+, PostgreSQL 16 (or Docker).

```powershell
copy .env.example .env            # then edit .env (see below)
.\scripts\setup.ps1               # venv + deps, migrations, loads the dataset, demo logins, npm install
.\scripts\dev.ps1                 # API on :8000, web app on http://localhost:5173
```

Manual equivalent (any OS):

```bash
cd backend && python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
alembic upgrade head && python -m app.ingest --reset && python -m app.seed_demo
uvicorn app.main:app --port 8000
cd ../frontend && npm install && npm run dev
```

With Docker: `docker compose up --build` (web app on http://localhost:8080).

### Environment (`.env.example`)

| Variable | Purpose |
|---|---|
| `TWIGGY_DATABASE_URL` | Postgres URL (on Vercel, Neon's `DATABASE_URL` is used automatically) |
| `GEMINI_API_KEY` | Optional. Without it Genie uses its rule-based parser; all safety rules still apply |
| `TWIGGY_GEMINI_MODEL` | Default `gemini-3.5-flash-lite` |
| `TWIGGY_EVAL_TOKEN_ENABLED` | `true`: enables `POST /api/eval/token` (required by the brief's tests) |
| `TWIGGY_HIGH_VALUE_THRESHOLD` | Default `2000` (₹): orders above this need a second, amount-specific confirmation |
| `TWIGGY_CONFIRMATION_TTL_SECONDS` | Default `600`: how long a confirmation id stays valid |
| `TWIGGY_SIM_SPEED` | Order-status simulator speed (`10` = 10× faster, for demos) |

Never commit `.env`; it is git-ignored.

---

## Deploy (Vercel + Neon)

1. Import this repo in Vercel and add the **Neon** integration (sets `DATABASE_URL`).
2. Set `GEMINI_API_KEY`, `TWIGGY_GEMINI_MODEL`, `TWIGGY_EVAL_TOKEN_ENABLED=true` and
   `TWIGGY_FRONTEND_URL=https://<your-app>.vercel.app`.
3. Prepare the database once from your PC: `.\scripts\vercel-db-setup.ps1 "<Neon unpooled URL>"` (migrations,
   dataset, demo logins). Check it any time with `.\scripts\verify-neon.ps1`.
4. Deploy, then run `.\scripts\smoke.ps1 https://<your-app>.vercel.app`. It checks health, the dataset, MCP auth, a
   Genie order and an allergy trap.

Details: [docs/DEPLOY_VERCEL.md](docs/DEPLOY_VERCEL.md).

---

## MCP server

`POST /mcp` · Streamable HTTP · `Authorization: Bearer <token>` (from sign-in or `/api/eval/token`). Requests without
a valid token get 401.

| Tool | What it does |
|---|---|
| `search_restaurants` | Filters: city, cuisine, diet, budget, rating, max ETA, open now, dish query, spice, extra allergens |
| `get_menu` | A restaurant's dishes, each with an `eligible` verdict for this user |
| `add_to_cart` | Adds a dish after diet, allergen, budget and open-restaurant checks |
| `view_cart` | Cart with per-restaurant fees and ETA |
| `preview_order` | Final totals; returns a `confirmation_id` (valid 10 min, tied to this exact cart) |
| `place_order` | Needs that `confirmation_id`; above ₹2,000 also `high_value_ack` |
| `track_order` | Status: PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED |
| `cancel_order` | Allowed while PLACED or ACCEPTED |

Extra tools: `remove_from_cart`, `suggest_dishes`, `create_group_order`, `group_order_status`, `checkout_group_order`.

**Connect a client**

- **MCP Inspector:** `npx @modelcontextprotocol/inspector` → transport *Streamable HTTP*, URL `…/mcp`, header
  `Authorization: Bearer tg_...`.
- **Cursor** (`~/.cursor/mcp.json`):
  `{"mcpServers":{"twiggy":{"url":"https://<your-app>.vercel.app/mcp","headers":{"Authorization":"Bearer tg_..."}}}}`
- **Claude Desktop** (via `mcp-remote`):
  `{"mcpServers":{"twiggy":{"command":"npx","args":["-y","mcp-remote","https://<your-app>.vercel.app/mcp","--header","Authorization:${AUTH}"],"env":{"AUTH":"Bearer tg_..."}}}}`

---

## Evaluation

```powershell
.\scripts\eval.ps1      # or: cd backend; python -m evals.run --base-url http://localhost:8000
```

It runs all **40 intents from the dataset's `intents.json`** end to end with a fixed clock. A fresh user is created per
intent, and a scripted user answers Genie's follow-up questions ("add option 1", "yes, place the order"). Results are
judged from the database (orders, cart, options shown, tool-call log), not from the agent's wording. Reports:
`reports/eval_report.md` and `reports/eval_report.json`.

**Latest results** (rule-based mode, no LLM key):

| Metric | Result |
|---|---|
| Task success | **40 / 40** |
| Constraint violations (diet, allergen, budget, ETA, closed restaurant, unapproved order) | **0** |
| Average MCP tool calls per task | 4.5 |
| Latency (median / p95, local) | ~0.2 s / ~0.55 s |
| Cost | $0 (no LLM calls in this mode) |
| Extra suites | 40 / 40 authored multi-turn and MCP security scenarios; 7 / 7 bonus-feature scenarios |

**Honest notes**

- The intents and their expectations come from the dataset. How each expectation is checked, and the scripted
  follow-up replies, are mine.
- Some requests can't be met with this data, for example no paneer biryani in Pune and no soy-free Chinese dish. For
  those, a pass means Genie says so and offers safe alternatives.
- Gemini mode hasn't been measured on this dataset yet. With a key, the same script reports tokens and cost.

**One failure and what changed.** The first run on this dataset scored 37/40. #5 ("order 10 paneer biryanis for the
office", ₹400 profile budget) never reached the ₹2,000 re-confirmation because the profile budget filtered out every
option. Now only a budget stated in the request filters search; the profile budget triggers a "go over budget?"
question instead. Two other fixes: search now uses each dish's own ETA, and a profile with no budget is no longer
silently given ₹500.

---

## Tests

```powershell
.\scripts\test.ps1      # backend (pytest, 192 tests) + frontend (vitest, 27 tests, then the production build)
```

---

## Project structure

```
backend/app/       FastAPI app: models, safety.py (guardrails), services/, mcp_server.py, agent/ (LangGraph Genie)
backend/alembic/   database migrations
backend/evals/     eval runner (run.py) and deployment smoke test (smoke.py)
backend/tests/     pytest suite
frontend/src/      React app: chat with tool trace, cart panel, orders, profile, group-order page
data/              official dataset (restaurants, dishes, intents.json) + PROVENANCE.md
scripts/           setup, dev, test, eval, Neon setup/verify, smoke test (PowerShell)
reports/           latest evaluation report
docs/              deployment guide, implementation plan
```

---

## AI usage log

| What | How AI was used |
|---|---|
| Planning | An AI assistant (Claude) helped review the brief, find gaps in it and draft the implementation plan (`docs/IMPLEMENTATION_PLAN.md`) |
| Code | Backend, MCP server, agent, frontend, tests and scripts were written with Claude as a pair programmer. I directed the design, reviewed the changes and ran everything locally |
| Data | Claude profiled the dataset and found its quirks (spice 0–5, no fish allergen tag, injected descriptions, missing dishes per city), documented in `data/PROVENANCE.md` |
| Debugging | Eval failures and UI bugs from my own testing (e.g. the cart conflict when switching restaurants) were diagnosed and fixed with Claude |
| Security review | Claude checked the repo for secrets before publishing and found an outdated React Router and missing login rate limits; both fixed |
| At runtime | Genie can use Gemini to understand requests. It only turns text into a structured intent; safety rules and confirmations are enforced in code |

---

## Known limitations

- Rate limits (login, sign-up, eval token) are in memory per server instance, not global.
- Voice needs a browser with the Web Speech API (Chrome, Edge, Safari).
- "Under ₹X" means the total paid, including Twiggy's own delivery and platform fees (the dataset defines no fees).
- Allergens the dataset doesn't record (e.g. sesame) can't be verified, so Genie offers no dishes for them and says why.
