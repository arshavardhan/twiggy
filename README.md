# Twiggy Genie

An AI food-ordering assistant for Twiggy (6 cities, 120 restaurants, 3,000 dishes). The Twiggy catalogue, cart and
orders are exposed as **MCP tools**, so any MCP client (Claude Desktop, Cursor, MCP Inspector) can order food. **Genie**,
Twiggy's own web agent, uses the same tools. Allergies, diet, budget and the "confirm before ordering" rule are
enforced in backend code, not just in prompts.

- **Live app:** https://twiggy-two-tau.vercel.app
- **MCP endpoint:** `https://twiggy-two-tau.vercel.app/mcp` (Streamable HTTP, Bearer token)
- **Architecture:** [below](#architecture), with the full version in [ARCHITECTURE.md](ARCHITECTURE.md)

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
curl -X POST https://twiggy-two-tau.vercel.app/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
# -> {"token":"tg_..."}
```

`diet` is one of `veg`, `jain`, `eggetarian`, `nonveg`. Use the token as `Authorization: Bearer tg_...` on `/mcp`.

**Try in Genie:** "Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian" (as
`demo.veg`), then "make it two", "swap it for something less spicy", and "yes, place the order". Later, in a new chat:
"order my usual" or "same as last time".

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
| G2 | Preference memory from past orders | ✅ Done ("order my usual", "same as last time", "what do I usually order?", also in Hinglish; re-checked against your current diet and allergies, then the normal preview and "yes") |
| G3 | Live order tracking over SSE | ✅ Done (the order card in the chat updates live, and each status change is posted into the chat; also live on the order page) |
| Bonus | Voice ordering (speech in and out, browser Web Speech API) | ✅ Done |
| Bonus | Hinglish ("300 ke andar kuch teekha", "haan, order kar do") | ✅ Done |
| Bonus | Group orders from a shared link; each friend's diet and allergies are checked | ✅ Done |
| Bonus | Suggestions by time of day and weather (Open-Meteo) | ✅ Done |
| Extra | One order from several restaurants (each delivers separately) | ✅ Done |
| Extra | Connect any MCP assistant (Claude Desktop, Cursor, VS Code, Claude Code, Python) from the Profile page | ✅ Done |

---

## Architecture

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 420, "nodeSpacing": 45, "rankSpacing": 50}}}%%
flowchart TB
    subgraph clients["Clients"]
        direction LR
        EXT["<b>External MCP clients</b><br/>Claude Desktop · Cursor · MCP Inspector"]
        WEB["<b>Genie web app</b><br/>React + Vite + Tailwind"]
    end

    subgraph backend["FastAPI backend  ·  one Vercel Python function"]
        direction TB
        MCP["<b>MCP server</b>  /mcp<br/>14 tools · 8 required + 6 extra"]
        GENIE["<b>Genie agent</b>  /api/genie/chat<br/>LangGraph decides which tools run"]
        REST["<b>REST API</b>  /api/*<br/>auth · profile · cart · orders · eval token"]
        SVC["<b>Commerce services</b><br/>catalog · cart · orders · confirmations · simulator"]
        SAFE["<b>safety.py</b><br/>diet · allergens · opening hours · budget"]
    end

    LLM["<b>Gemini</b><br/>message → structured intent"]
    DB[("<b>PostgreSQL</b> · Neon")]

    EXT -->|"Streamable HTTP + Bearer token"| MCP
    WEB -->|"chat · SSE"| GENIE
    WEB -->|"cart · orders · profile"| REST
    GENIE -->|"same MCP tools, user's token"| MCP
    GENIE -.->|"parse only"| LLM
    MCP --> SVC
    REST --> SVC
    SVC -->|"checks every write"| SAFE
    SVC --> DB

    classDef client fill:#FFF4E6,stroke:#E8590C,color:#1f1a17
    classDef core fill:#EDF2FF,stroke:#4263EB,color:#1f1a17
    classDef guard fill:#EBFBEE,stroke:#2F9E44,color:#1f1a17
    classDef ext fill:#F8F0FC,stroke:#9C36B5,color:#1f1a17
    class EXT,WEB client
    class GENIE,REST,MCP,SVC core
    class SAFE guard
    class LLM,DB ext
```

The three pieces from the brief:

1. **Commerce backend:** FastAPI services for catalogue, cart, orders (confirmation, lifecycle, simulator) and auth,
   on Postgres.
2. **MCP server:** the product surface. External assistants order food through it.
3. **Genie:** Twiggy's own web agent. It doesn't touch the database for commerce; it calls the same MCP tools as any
   external client, so anything Genie can do, an MCP client can do, under the same checks.

Two rules hold everywhere:

- **Safety lives in backend code.** Every cart write, preview and placement runs `safety.py`. Neither the LLM nor the
  UI decides what is safe.
- **The user comes from the token on each request.** Tools never take a user id, so one user can't act as another.

### Data model

| Table | Holds |
|---|---|
| `users`, `auth_tokens` | Email + Argon2 password hash; opaque session tokens stored as SHA-256 with expiry |
| `profiles` | Address, city, diet (`veg` / `jain` / `eggetarian` / `nonveg`), allergens, default budget, `version` |
| `restaurants`, `dishes` | The dataset (R001–R120, D0001–D3000) kept verbatim, plus parsed hours and inferred allergens |
| `carts`, `cart_items` | One cart per user (may span restaurants), with a `version` |
| `confirmations` | `cnf_…` id bound to the user, cart version, profile version and a hash of the cart; status and expiry |
| `orders`, `order_status_history` | Item snapshot, totals, per-restaurant breakdown, unique `confirmation_id`, status timeline |
| `group_orders`, `group_items` | Shared-link group orders; each item keeps its owner's diet and allergens |
| `conversations`, `messages`, `tool_calls` | Genie chat state, messages with steps, audit log of every MCP call |

### Guardrails (in code)

| Rule | Enforcement |
|---|---|
| Diet | veg → veg only; jain → veg **and** Jain-friendly; eggetarian → veg or egg; unknown never passes a restricted diet |
| Allergens | Dataset tags plus synonyms ("nuts" → peanut + tree nut); missing allergen info counts as unsafe |
| Budget | Total including fees; a budget stated in the request filters search; the profile budget asks before going over |
| Above ₹2,000 | A second confirmation that restates the amount (`high_value_ack`) |
| Closed restaurants | Checked on add, on preview and again inside the `place_order` transaction |
| Prompt injection | Restaurant text is returned only as `untrusted_description`; the LLM only produces a structured intent and can never approve an order |

### Why the confirmation id lives in code

An LLM can be talked into "the user already said yes", so approval can't depend on the model:

```mermaid
stateDiagram-v2
    direction LR
    [*] --> PENDING: preview_order
    PENDING --> APPROVED: user's own "yes"
    APPROVED --> CONSUMED: place_order
    PENDING --> INVALIDATED: cart or profile changed
    APPROVED --> INVALIDATED: cart or profile changed
    PENDING --> EXPIRED: after 10 minutes
    CONSUMED --> [*]
```

- The id is random and bound to the exact cart, so the user never pays for something other than what they saw.
- `place_order` locks the rows, re-checks everything and consumes the id in one transaction. A unique constraint on
  `orders.confirmation_id` means ten concurrent attempts give exactly one order (tested).
- In Genie, "yes" is a deterministic phrase check on the user's own message, not an LLM judgement.

### How Genie decides to ask or act

The LangGraph graph decides which tools run and in what order. The LLM (Gemini, or the rule-based parser without a key)
only turns the message into a structured intent.

```mermaid
flowchart LR
    START((Message)) --> U["understand<br/><i>intent + constraints</i>"]
    U --> S["search"] --> A["add to cart"] --> P["preview<br/><i>waits for “yes”</i>"]
    U --> M["my usual · same as last time<br/><i>from past orders</i>"] --> A
    U --> E["select · change qty<br/>swap · remove"] --> P
    U --> Y{"deterministic<br/>“yes” check"} -- passed --> O["place_order"]
    U --> T["track · cancel<br/>view cart · group order"]
    U --> C["clarify once<br/>or small talk"]
```

- **Act** when the request has something concrete: a dish, cuisine, budget, time or restaurant.
- **Ask one question** when it doesn't ("something nice"), then act on the best reading.
- **Never order without approval:** every cart change produces a fresh preview, and Genie waits for "yes".
- **Never guess silently:** if a dish doesn't exist, Genie says so and offers alternatives without adding them.

Users see plain-language progress ("Searched restaurants · checked your diet, allergies & budget · prepared your
bill"). Add `?debug=1` to the URL to see MCP tool names and timings.

### ETA and fees

- **ETA** = the dish's prep time + travel time (haversine distance × 1.3 road factor at 20 km/h).
- **Fees** (the dataset has none, so these are the app's own): delivery ₹25 + ₹6/km beyond 3 km, capped at ₹60,
  free above ₹499, per restaurant; platform fee ₹5 per order.
- **Order status:** `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`, driven by a simulator and pushed
  over SSE: the order card in the chat updates live and Genie posts each change ("your order is out for delivery").

### Trade-offs

| Decision | Why | Cost |
|---|---|---|
| Genie uses MCP instead of calling services directly | One set of rules for every client; the web app proves the MCP server works | An extra hop per tool call (in-process, so small) |
| The graph decides tool order; the LLM only extracts intent | Predictable, testable, injection-resistant | Less flexible for unusual requests |
| Rule-based parser as a fallback to Gemini | Works without a key or when the LLM is down; reproducible evals | Phrasings outside the rules are understood less well |
| Opaque tokens in Postgres instead of JWTs | Real logout and revocation; one token for REST and MCP | A lookup per request (cached 30 s per instance) |
| Unverifiable allergens block everything | Never presents a dish as safe without data | Users with untracked allergies get no suggestions |
| Functions set to Vercel `sin1` (project setting), next to Neon | Each step makes many small queries; from the US region a step took 5–10 s | Users far from Singapore wait slightly longer for the first byte |
| In-memory rate limits | Simple, no extra service | Per instance, not global |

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
   `TWIGGY_FRONTEND_URL=https://twiggy-two-tau.vercel.app`.
3. Prepare the database once from your PC: `.\scripts\vercel-db-setup.ps1 "<Neon unpooled URL>"` (migrations,
   dataset, demo logins). Check it any time with `.\scripts\verify-neon.ps1`.
4. Deploy, then run `.\scripts\smoke.ps1 https://twiggy-two-tau.vercel.app`. It checks health, the dataset, MCP auth, a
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

Extra tools: `remove_from_cart`, `suggest_dishes`, `get_preferences` ("my usual" from past orders), `create_group_order`, `group_order_status`, `checkout_group_order`.

### Connect your AI assistant

Anyone can plug Twiggy into their assistant, like a plugin:

1. Sign in on the live app → **Profile** → **Connect an AI assistant** → **Create connection token**.
2. Copy the ready-made config for **Claude Desktop, Cursor, VS Code, Claude Code** or **Python**. Each one is already
   filled in with your token (valid 30 days).
3. Ask: "Order a veg dish under ₹300 from Twiggy." The assistant shows the preview and waits for your "yes".

From your own code: [`examples/mcp_client.py`](examples/mcp_client.py) (`pip install "mcp==2.3.0"`, then
`python examples/mcp_client.py`). Full guide, with every config: [docs/CONNECT.md](docs/CONNECT.md).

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
| Average MCP tool calls per task | 4.25 |
| Latency (median / p95, local) | ~0.24 s / ~0.62 s |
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
.\scripts\test.ps1      # backend (pytest, 201 tests) + frontend (vitest, 32 tests, then the production build)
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
docs/              deployment guide, assistant connection guide, implementation plan
examples/          mcp_client.py: order over MCP from your own code
```

---

## AI usage log

**Tools:** Claude (agentic coding assistant) wrote most of the code, tests and docs. Google Antigravity made a few
fixes. Gemini runs inside the app at runtime.

**What I did:** set the requirements and priorities from the brief, supplied the official dataset and API keys, set up
and deployed Vercel and Neon, tested every build on the live site, reported bugs with screen recordings, and made the
trade-off calls (for example: budget policy, multi-restaurant carts, keeping tool internals out of the user's view).

| Area | How AI was used |
|---|---|
| Planning | Claude reviewed the brief with me, flagged gaps and drafted the implementation plan (`docs/IMPLEMENTATION_PLAN.md`) |
| Code | Claude wrote the backend, MCP server, LangGraph agent, React frontend, tests and scripts from my requirements, in short iterations that I ran and checked |
| Data | Claude profiled the official dataset and documented its quirks (spice 0–5, no fish allergen tag, injected descriptions, dishes missing per city) in `data/PROVENANCE.md` |
| Debugging | I reproduced bugs on the live site and recorded them (chat lock on Vercel, stale cart panel, slow steps, "teekha" ignored); Claude diagnosed and fixed them, and Antigravity fixed the stream parser and part of the menu batching |
| Evaluation | Claude built the eval runner; the first run scored 37/40, and the fixes were made in code, not in the expectations (see Evaluation) |
| Security | Claude scanned the repo and its history for secrets before publishing, and found an outdated React Router and missing login rate limits; both fixed |
| At runtime | Genie uses Gemini only to turn a message into a structured intent; diet, allergen, budget and confirmation rules are enforced in code |

**How the history looks:** the project was developed locally and pushed in batches, so the commit history is shorter
than the work behind it (the first commit holds most of the initial build).

---

## Known limitations

- Rate limits (login, sign-up, eval token) are in memory per server instance, not global.
- Voice needs a browser with the Web Speech API (Chrome, Edge, Safari).
- "Under ₹X" means the total paid, including Twiggy's own delivery and platform fees (the dataset defines no fees).
- Allergens the dataset doesn't record (e.g. sesame) can't be verified, so Genie offers no dishes for them and says why.
