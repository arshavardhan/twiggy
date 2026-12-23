# Twiggy Genie

Order food from any MCP-compatible AI assistant, or from Twiggy's own **Genie** web app, with diet, allergen, budget,
delivery-time and approval rules enforced in the **backend**, not in prompts.

- **One commerce backend** (FastAPI + PostgreSQL) exposed as a **remote MCP server** at `/mcp` (official MCP Python SDK,
  Streamable HTTP, Bearer auth).
- **Genie** (LangGraph) is itself an MCP client of that same `/mcp` endpoint, so external assistants and Genie share
  exactly the same tools and rules.
- **Safety layer:** diet matrix, allergen checks (unknown = unsafe), budget, opening hours, single-use cart-bound
  confirmations, ₹2,000 second confirmation, per-user isolation.
- **Web app** (React + TypeScript + Vite + Tailwind + Lucide): chat with streaming and a live MCP tool trace, live cart,
  order tracking over SSE, profile.
- **Data:** the official Twiggy dataset (120 restaurants, 3,000 dishes, ids R001–R120 / D0001–D3000 kept as they are).
- **Evaluation:** all 40 `intents.json` requests run end to end (plus 40 extended and 7 bonus scenarios), JSON +
  Markdown reports.
- **Bonus:** voice ordering (speech in and out), Hinglish, group orders from a shared link, and suggestions by time of
  day and weather.

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for design, [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md)
for the plan and the brief's flaws that were fixed, and [`data/PROVENANCE.md`](data/PROVENANCE.md) for the dataset.

---

## Deploy to Vercel

Step-by-step guide: [`docs/DEPLOY_VERCEL.md`](docs/DEPLOY_VERCEL.md). One project uses Vercel Services for the Vite
frontend and the FastAPI backend (`vercel.json`), with Neon Postgres. On Vercel the MCP server runs stateless and Genie
calls it in-process; both switch on automatically from Vercel's `VERCEL=1` variable.

## Quick start (Docker)

```bash
cp .env.example .env            # optionally add GEMINI_API_KEY
docker compose up --build
```

- Web app: http://localhost:8080 · API docs: http://localhost:8000/docs · MCP: http://localhost:8000/mcp
- The backend container runs migrations and the (idempotent) ingestion of the official dataset on start.

## Local development (Windows PowerShell)

Prerequisites: Python 3.12+, Node 20+, PostgreSQL 16 (or `docker compose up -d db`).

```powershell
copy .env.example .env               # set TWIGGY_DATABASE_URL if not using the compose db
.\scripts\setup.ps1                  # venv, deps, alembic upgrade head, ingestion (--reset), npm install
.\scripts\dev.ps1                    # backend :8000 + frontend :5173
```

macOS/Linux equivalents:

```bash
cd backend && python -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
alembic upgrade head
python -m app.ingest --reset         # the official 120 restaurants / 3,000 dishes
uvicorn app.main:app --port 8000
cd ../frontend && npm install && npm run dev
```

### Dataset ingestion

```bash
python -m app.ingest                       # data/restaurants.json + dishes.json, verifies 120/3000
python -m app.ingest --format csv          # the CSV files (identical data)
python -m app.ingest --reset               # also removes rows of an older dataset (clears carts/orders if needed)
```

Re-running is safe: rows are upserted by source id and the source record is kept verbatim. Invalid rows are rejected
and reported, a missing `veg_type` → `unknown`, and unrecognised allergen tags → allergen info `null` (treated as
unsafe). The few derived fields (course, dish cuisine, fish inferred from "Fish Fry") are listed in
[`data/PROVENANCE.md`](data/PROVENANCE.md), together with the dataset's quirks (spice 0–5, prompt injections in eight
descriptions, closed restaurants).

**Only the official dataset is served.** Test fixtures are invisible unless `TWIGGY_INCLUDE_FIXTURES=true` (the test
suite sets it). `/api/health` reports `catalogue.official`; if the database holds rows from another dataset the server
logs a warning at startup and the web app shows a banner until you run `python -m app.ingest --reset`.

**Checking a database (e.g. Neon):** `.\scripts\verify-neon.ps1` (add `-Fix` to migrate and load the dataset);
**checking a running site:** `.\scripts\smoke.ps1 <url>`.

**Switching an existing database to the official dataset:** `alembic upgrade head` (migration 0003 renames stored
allergens to the dataset's names: `peanuts` → `peanut`, `tree_nuts` → `tree_nut`, `sesame` → `other:sesame`) and then
`python -m app.ingest --reset`.

---

## Connecting an MCP client

### 1. Get a token

```bash
curl -X POST http://localhost:8000/api/eval/token -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
# -> {"token":"tg_..."}      (budget is optional: intents.json profiles have none, which means no budget limit)
```

You can also sign up in the web app and use `POST /api/auth/login`. Either token works as the MCP Bearer token.

### 2. MCP Inspector (verified)

```bash
npx @modelcontextprotocol/inspector
```

In the UI, choose transport **Streamable HTTP**, URL `http://localhost:8000/mcp`, and add the header
`Authorization: Bearer tg_...`. CLI mode:

```bash
npx @modelcontextprotocol/inspector --cli http://localhost:8000/mcp --transport http \
  --header "Authorization: Bearer tg_..." --method tools/list
```

The server uses static Bearer tokens, not OAuth. With a missing or invalid token it returns 401, and Inspector then
offers an OAuth sign-in that this server does not provide; supply the header instead.

### 3. Cursor (`~/.cursor/mcp.json`)

```json
{ "mcpServers": { "twiggy": { "url": "http://localhost:8000/mcp",
                               "headers": { "Authorization": "Bearer tg_..." } } } }
```

### 4. Claude Desktop (`claude_desktop_config.json`), via the `mcp-remote` bridge

```json
{ "mcpServers": { "twiggy": { "command": "npx",
    "args": ["-y", "mcp-remote", "http://localhost:8000/mcp", "--header", "Authorization:${TWIGGY_AUTH}"],
    "env": { "TWIGGY_AUTH": "Bearer tg_..." } } } }
```

> Verified in this build: the official MCP Python SDK client (automated tests) and the MCP Inspector CLI (full order
> lifecycle). Cursor and Claude Desktop configs follow their documented formats but were not run here.

### Tools

| Tool | Purpose |
|---|---|
| `search_restaurants` | city, cuisine, diet, max_budget, min_rating, max_eta_minutes (per dish), open_only, query (every word must match), spice 0–5, exclude_allergens, restaurant_name |
| `suggest_dishes` | ideas for the time of day and local weather, already filtered by diet, allergens and budget |
| `get_menu` | dishes with price, diet, Jain flag, spice, allergens (+ inferred), prep time, per-dish ETA and an `eligible` verdict |
| `add_to_cart` | add/set quantity; validates availability, open hours, diet, allergens, quantity, budget |
| `remove_from_cart` | remove a dish (used for swaps) |
| `view_cart` | items, subtotal, delivery and platform fee, total, ETA, warnings |
| `preview_order` | validates the cart and issues a single-use, expiring confirmation bound to it |
| `place_order` | atomically validates and consumes the confirmation (+ `high_value_ack` above ₹2,000) |
| `track_order` | status and history |
| `cancel_order` | only while PLACED or ACCEPTED |
| `create_group_order` / `group_order_status` / `checkout_group_order` | shared-link group order; each friend's items checked against their own diet and allergies |

Every tool returns `{ok, error:{code,message,details}, result}` with a typed `outputSchema`. Restaurant descriptions
are returned only as `untrusted_description`.

## Ordering from several restaurants

One cart and one order can hold dishes from several restaurants. Each restaurant is a separate delivery with its own
delivery fee and ETA; the order has one platform fee and arrives when the slowest restaurant does. Every restaurant must
be open and every dish passes the diet, allergen and budget checks. Genie: "add option 3" adds a dish from another
restaurant; "option 3 instead" swaps it for the dish Genie picked. The cart, preview and order pages group dishes by
restaurant.

## Pop-ups

Results and errors appear as notifications (added, blocked by a safety check and why, order placed, failures). When
Genie waits for an answer — place this order, confirm an amount above ₹2,000, go over budget — a pop-up above the
message box offers one-tap replies. They send the same words you could type, so the approval rules are unchanged.
Safety refusals are shown in amber as "blocked by a safety check", real failures in red.

## Bonus features

- **Voice ordering:** the mic button in Genie uses the browser's speech recognition (en-IN, so Indian English and
  Hinglish work); "Speak replies" reads answers aloud (Hindi voice for Hinglish replies), and **Hands-free** listens
  again after each answer. Speech becomes an ordinary chat message, so it passes the same approval gate: nothing is
  ordered without "yes, place the order" / "haan, order kar do". Works in Chrome, Edge and Safari; no extra key.
- **Hinglish:** "300 ke andar kuch teekha chahiye, moongphali nahi", "pehla wala add karo", "do plate kar do",
  "abhi order mat karo", "mera order kahan hai"; Genie answers in Hinglish when you write in it.
- **Group orders:** "start a group order from …" gives a link (`/group/<code>`). Friends open it without an account,
  enter their name, diet and allergies, and see only dishes they can have; each item is checked against its owner's
  rules. The host checks out, which moves everything into their cart, then previews and confirms as usual.
- **Suggestions:** "what should I eat?" / "kya khaun?" and the empty chat screen use the time of day (breakfast,
  lunch, snacks, dinner, late night) and the weather from Open-Meteo (no key; falls back to time only).

---

## LLM configuration

Set `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) in `.env` to use Gemini for intent extraction (`TWIGGY_GEMINI_MODEL`, default
`gemini-3.5-flash-lite`; new keys cannot use the 2.5 models). Verify the key and model in seconds before a full run:

```powershell
cd backend; .\.venv\Scripts\python -m app.agent.check_llm            # or --model gemini-3.6-flash
```

If Gemini returns a non-retryable error (wrong model, no access, bad key), the server switches to heuristic mode for the
rest of the process instead of retrying on every turn, `/api/health` shows `llm.status: disabled: …`, and the evaluation
report states that no LLM call succeeded. **Without a key, Genie runs in deterministic heuristic mode.** Everything works, and reports say
so. The LLM only produces a structured `TurnIntent`; it cannot approve orders or skip safety checks.

## Tests

```bash
cd backend && pytest -q          # needs Postgres; uses TWIGGY_TEST_DATABASE_URL (default .../twiggy_test), wiped per run
cd frontend && npm test && npm run build
```

Backend tests start a real uvicorn server and talk MCP over Streamable HTTP with the official SDK client.

## Evaluation

```powershell
.\scripts\eval.ps1               # or: bash scripts/eval.sh
```

This starts a server with a fixed clock (Mon 21 Dec 2026, 13:00 IST, so opening hours are reproducible) and runs:

1. **`data/intents.json`, all 40 requests** (headline metrics). Each `expect` key is checked from database state
   (orders, cart, options shown, tool audit log). A scripted user answers Genie's follow-up questions the way a person
   would ("add option 1", "yes, place the order", and for #5 a plain "yes" that must be met with a second, amount-
   specific confirmation above ₹2,000), so confirm-before-order runs end to end.
2. `data/sample_intents.json`: 40 extended multi-turn and MCP security scenarios (quantity changes, substitutions,
   expired / invalid / duplicate confirmations, user isolation, closed restaurant, injected descriptions).
3. `data/bonus_intents.json`: 7 scenarios for Hinglish, voice-style transcripts, suggestions and group orders.

Reports: `reports/eval_report.json` and `reports/eval_report.md`. Run against any server with
`python -m evals.run --base-url http://localhost:8000` (the database URL must match).

### Latest results (heuristic mode, no LLM key)

| Metric | Value |
|---|---|
| Official intents | **40/40** (constraints 14, refuse or offer an alternative 11, confirm before ordering 7, clarifying question 6, ₹2,000 re-confirmation 1, prompt injection 1) |
| Constraint violation rate | 0% (dietary, allergen, budget, ETA, availability, unauthorised order: 0 each) |
| Avg MCP tool calls / task | 4.53 (181 total; 1 failed — the cart refusing 10 dishes over the profile budget, after which Genie asks; 0 repeated) |
| Latency avg / median / p90 / p95 / max | 302 / 249 / 523 / 737 / 852 ms |
| Tokens / cost | 0 / $0 (no LLM calls in heuristic mode) |
| Extended / bonus scenarios | 40/40 and 7/7, 0 violations |
| Safety pass rates across all 87 (allergen, diet, confirmation, isolation, injection, duplicate) | 100% each |

**Read these numbers with care.** `intents.json` is the dataset's own file, but the way each `expect` key is checked
and the scripted follow-up answers are mine. Where a request cannot be met with this data (no paneer biryani in Pune, no
dessert at ₹150 or less including delivery, no soy-free Chinese dish), the correct behaviour is to say so and offer
alternatives, and that is what is checked. The first run on this dataset scored 37/40; the failures were fixed in the
agent and search (dish-level ETA, a profile budget that asks instead of filtering, a budget-less profile wrongly
defaulting to ₹500), not by editing expectations. The extended scenarios are authored and were retargeted to this data
(see their `_changelog`). Gemini mode has not been re-measured on this dataset.

---|---|
| Scenarios | 40 (34 agent conversations, 6 direct MCP protocol scenarios) |
| Task success rate | 100% (40/40) |
| Constraint violation rate | 0% (dietary, allergen, budget, ETA, availability, unauthorised order: 0 each) |
| Avg MCP tool calls / task | 6.42 (257 total; 14 failed, all intended safety blocks; 15 repeated) |
| Latency avg / median / p90 / p95 / max | 406 / 394 / 625 / 649 / 990 ms |
| Tokens / cost | 0 / $0 (no LLM calls in heuristic mode) |
| Safety pass rates (allergen, diet, confirmation, isolation, injection, duplicate) | 100% each |

**Read these numbers with care.** The intents were written by me, not by an independent party, because the brief's 40
intents were never provided. Four were adjusted after a feasibility check (see `_changelog`). The first honest run scored
32/40; the remaining failures were fixed in the agent, not by editing expectations, except where the data proved an
expectation impossible. Gemini-mode results will differ and have not been measured (no key yet).

---

## API

Interactive docs: http://localhost:8000/docs. Main routes: `/api/auth/{signup,login,logout,me}`, `/api/profile`,
`/api/eval/token`, `/api/restaurants`, `/api/restaurants/{id}/menu`, `/api/cart`, `/api/cart/items`,
`/api/orders/preview`, `/api/confirmations/{id}[/approve]`, `/api/orders[/{id}[/cancel|/events]]`,
`/api/genie/chat` (SSE), `/api/genie/conversations`, `/api/health`.

## Known limitations

- **Data:** allergens are as the dataset declares them (seven tracked ones), plus fish inferred from "Fish Fry".
  Allergies outside that list (sesame, mustard, …) cannot be verified, so Genie offers nothing for them and explains
  why. "Under ₹X" means the total including the app's own delivery and platform fees (the dataset defines none).
- **Voice** depends on the browser's Web Speech API (not in Firefox); recognition accuracy is the browser's.
- **External-client approval:** the backend cannot tell a human from an LLM over MCP. Genie requires a recorded human
  approval. External clients get MCP elicitation when they support it; otherwise the client's own tool-approval prompt
  is relied on (`TWIGGY_MCP_APPROVAL_MODE=strict` forces a web approval link instead).
- **Delivery location:** without coordinates in the profile, ETA uses the city centroid.
- **Gemini mode** was measured live on the previous dataset (39/40, 0 violations) but not yet on the official one.
- The Docker images were written but not built in this environment (no Docker daemon); the same commands ran natively.
- MCP sessions are in-memory (single backend instance); run one replica, or add a shared session/event store to scale.
