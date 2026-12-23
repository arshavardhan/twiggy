# Twiggy Genie — Implementation Plan (HLD + LLD + SDLC)

Status: **v1.1 — implemented and verified** (see §12 for what changed during the build)
Date: 2026-12-21

---

## 0. Executive summary

Twiggy Genie is one commerce backend exposed through **one MCP server**. It has two kinds of client:

1. External MCP assistants (Claude Desktop, Cursor, MCP Inspector), which connect with a Bearer token.
2. Twiggy's own **Genie agent** (LangGraph). It is *also* an MCP client of the same `/mcp` endpoint, so there is only one code path for commerce.

Every safety rule (diet, allergens, budget, open hours, confirmation, user isolation) lives in a **backend Safety layer** that the MCP tools call. Nothing safety-critical depends on the LLM or on prompts.

---

## 1. Flaws found in the brief and how this plan fixes them

| # | Flaw / gap in the brief | Why it matters | Fix adopted |
|---|---|---|---|
| F1 | **The dataset and the 40 sample intents are referenced but not provided.** The project folder is empty. | Ingestion, search and eval cannot be built against real data, and the brief forbids inventing data. | **Blocker.** The ingestion pipeline is written schema-first with a field-mapping layer and is finalised only after inspecting the real files. Unit tests use a small **clearly labelled synthetic fixture** (`tests/fixtures/`) that is never loaded into the app DB and never reported as dataset results. |
| F2 | **Approval can be bypassed through MCP.** `place_order(confirmation_id)` can be called by any LLM right after `preview_order`. A backend-generated ID proves a preview happened, not that a human approved it. | This defeats "explicit user approval". | **Approval is a separate backend artefact.** (a) Genie: the web app records approval through an explicit *Approve* action, or a deterministic (non-LLM) approval classifier on the user's own message. The backend then marks the confirmation `APPROVED`. The agent cannot approve. (b) External clients: `place_order` uses **MCP elicitation** to ask the human directly when the client supports it. Otherwise it relies on the client's per-tool approval UI, with `destructiveHint=true` annotations. This residual risk is documented honestly in Known Limitations. |
| F3 | **The ₹2,000 "additional confirmation" rule has no backend mechanism.** A prompt-level second question is bypassable. | Same issue as F2. | The confirmation carries `requires_high_value_ack`. Placement needs a second approval step bound to the *displayed total* (elicitation or a UI checkbox). The backend rejects with `HIGH_VALUE_ACK_REQUIRED` otherwise. |
| F4 | **The ETA needs a delivery location, but the profile has only free-text address/city.** No geocoder is specified. | A distance-based ETA isn't computable. | Optional `lat/lng` on the profile. When it is missing, use a **deterministic city centroid** (the mean of restaurant coordinates in that city, computed at ingest). ETA = prep_time + haversine × road-factor(1.3) ÷ speed(20 km/h) + fixed 5-minute handover. All values are configurable and documented as assumptions. |
| F5 | **Open/closed status depends on wall-clock time,** so evals give different results at different hours. | The evals aren't reproducible. | An injectable `Clock` (TZ Asia/Kolkata). Evals and tests pin the time. If the dataset has only an `is_open` flag, use that. If it has hours, compute from the clock. |
| F6 | **Diet vocabularies conflict:** the profile uses vegetarian / non-vegetarian / Jain / eggetarian, while the eval API uses `veg/jain/eggetarian/nonveg`. The compatibility rules are undefined. | Ambiguity leads to dietary violations. | One `Diet` enum plus an explicit **compatibility matrix**: `jain` → dish must be veg **and** explicitly jain-friendly; `veg` → veg only; `eggetarian` → veg, or dishes explicitly marked egg-only (if the dataset can't distinguish egg from meat, only veg is allowed); `nonveg` → anything. Unknown classification means **not compatible** for any restricted diet. |
| F7 | **Allergen rules are underspecified.** There are no synonyms (peanuts/groundnut, milk/dairy), and the brief assumes ingredients exist. | False "safe" verdicts. | A canonical allergen vocabulary plus a synonym map, applied at ingest and at profile save. If a user declares any allergen and the dish's allergen data is missing or unparseable, the dish is **blocked** for that user. If ingredient text exists, it is also scanned for synonyms. |
| F8 | **Budget semantics are undefined** (per item or per order? including fees? request budget vs profile budget?). | Inconsistent enforcement. | Effective budget = the request budget if given, else the profile budget. It applies to the **order total including fees**. Search and recommendations filter on it. `add_to_cart` rejects an add that would push the total over it unless the user explicitly overrides (flag recorded in the trace). The ₹2,000 rule is independent and always enforced. |
| F9 | **Multi-restaurant carts are undefined.** | Delivery and ETA are ambiguous. | One restaurant per cart. Adding from another restaurant returns `CART_RESTAURANT_CONFLICT`. The agent must ask before clearing. |
| F10 | **There is no CANCELLED state, and cancellation eligibility isn't defined.** | State machine gaps. | States: `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`, plus `CANCELLED`. Cancellation is allowed only from `PLACED` and `ACCEPTED`. Transitions are table-driven and every one is written to `order_status_history`. |
| F11 | **"Reused confirmation rejected" vs "idempotency"** conflict. | Ambiguous duplicate behaviour. | A reused confirmation is rejected with `CONFIRMATION_ALREADY_USED`, and the response includes the existing `order_id`, so retries are safe and no duplicate is created. Consumption is `SELECT … FOR UPDATE` plus a unique `orders.confirmation_id` in one transaction. |
| F12 | **The `/api/eval/token` endpoint is unauthenticated.** In production it is a free user/token factory. | Abuse vector. | The contract is kept exactly. It is enabled only when `EVAL_TOKEN_ENABLED=true`, rate-limited, and users are flagged `is_eval=true` with a token TTL (default 24 h). |
| F13 | **"POST /mcp" only.** Streamable HTTP also uses GET (server stream) and DELETE (session end). | Real clients break. | Mount the official SDK's Streamable HTTP app at `/mcp`, supporting all methods. Stateless mode is used so horizontal scaling is safe. |
| F14 | **The delivery charge formula isn't given.** | Totals are arbitrary. | Configurable: base ₹25 + ₹8/km beyond 3 km, free over ₹499 subtotal, plus a ₹5 platform fee. Documented as a business assumption, not dataset data. Money is stored as integer **paise**. |
| F15 | **The confirmation must also be invalidated when the profile changes** (diet/allergens), not only when the cart changes. | Stale approval. | The confirmation binds `cart_version` **and** `profile_version`. `place_order` re-runs the full safety validation anyway. |
| F16 | **The LLM provider is unspecified, and evals need paid credentials.** LLM evals are non-deterministic. | Eval may be impossible or flaky. | Provider-agnostic adapter (Anthropic default, OpenAI optional). Temperature 0. Two eval tiers: **Tier A** — deterministic MCP-level scenarios (no LLM, always runnable). **Tier B** — full agent scenarios (needs a key). They are reported separately. Nothing is reported for a tier that didn't run. |
| F17 | **The expected-outcome format of the 40 intents is unknown.** | The evaluator can't be designed blindly. | The evaluator uses a pluggable outcome-assertion schema. An adapter maps the provided intent file into it after inspection. |
| F18 | **Prompt injection surface is wider than restaurant descriptions:** dish names, menu text and the user's own "preferences" free text. | Injection paths. | All dataset text reaches the LLM only inside `<untrusted_data>` envelopes, stripped of control characters and length-capped. Decisions use structured fields only. Even a fully hijacked LLM cannot add an unsafe dish (backend layer) or place an order (approval artefact, F2). |
| F19 | **Development runs on Windows; the build/test environment is Linux.** | Run instructions can drift. | Docker Compose is the primary run path, with PowerShell and bash equivalents for local runs and `.gitattributes` for line endings. |

---

## 2. SDLC

| Phase | Output | Exit criteria |
|---|---|---|
| 1. Requirements | This document §1 + acceptance matrix §10 | Flaws resolved; dataset received |
| 2. Design (HLD/LLD) | §3–§7 | Schemas + tool contracts frozen |
| 3. Implementation | Milestones M0–M8 (§8) | Each milestone's tests are green |
| 4. Verification | pytest, vitest, eval Tier A/B, MCP Inspector, Claude Desktop | §10 checklist verified with evidence |
| 5. Release | docker-compose, README, ARCHITECTURE, eval reports | A fresh clone runs from documented commands |
| 6. Maintenance | Known limitations, re-runnable ingestion/eval | — |

---

## 3. High-Level Design

```
            ┌──────────────────────┐        ┌──────────────────────┐
            │ Claude Desktop/Cursor│        │  Genie Web (React)   │
            │  MCP Inspector       │        │ chat · cart · orders │
            └─────────┬────────────┘        └──────────┬───────────┘
          Bearer token│ Streamable HTTP        REST+SSE│ Bearer token
                      │                                │
┌─────────────────────▼────────────────────────────────▼───────────────────┐
│ FastAPI app (single deployable)                                           │
│  ┌──────────────┐  ┌──────────────────┐  ┌───────────────────────────┐  │
│  │ /api/auth    │  │ /mcp  (MCP SDK)   │◄─┤ Genie Agent (LangGraph)   │  │
│  │ /api/profile │  │  8 tools, auth MW │  │ MCP client → /mcp (HTTP)  │  │
│  │ /api/eval/*  │  └────────┬─────────┘  │ /api/genie/chat (SSE)     │  │
│  │ /api/orders  │           │            └───────────────────────────┘  │
│  └──────┬───────┘           │                                            │
│         ▼                   ▼                                            │
│  ┌──────────────────────────────────────────────────────────────────┐   │
│  │ Service layer: Catalog · ETA · Cart · Confirmation · Order · Sim  │   │
│  │            ▲ every write goes through ▼                            │   │
│  │ Safety layer: Diet · Allergen · Budget · Availability · HighValue │   │
│  └──────────────────────────┬───────────────────────────────────────┘   │
│                             ▼                                            │
│                SQLAlchemy 2 (async) + Alembic                            │
└─────────────────────────────┬────────────────────────────────────────────┘
                              ▼
                         PostgreSQL 16
```

**Key decisions**

- **Single deployable** (FastAPI app with MCP mounted). Simpler to deploy. The services are still separate modules, so MCP can be split out later.
- **Genie → MCP over HTTP loopback**, using the end-user's own token. This guarantees the "same tools" requirement and per-user isolation.
- **Opaque tokens** (random 256-bit, stored as SHA-256) instead of JWT. They give real logout/revocation and work unchanged as MCP Bearer tokens.
- **Order simulator** is clock-derived. Status is computed from `placed_at` plus deterministic offsets per stage (scaled by `SIM_SPEED`) and persisted by a background ticker. Tests advance the injected clock.

---

## 4. Low-Level Design — Data model (PostgreSQL)

```
users(id uuid pk, email citext unique, password_hash, is_eval bool, created_at)
auth_tokens(id, user_id fk, token_hash char(64) unique, expires_at, revoked_at)
profiles(user_id pk fk, name, address, city, lat, lng, diet enum,
         allergens text[], default_budget_paise int, preferences text, version int)

restaurants(id pk, source_id unique, name, city, cuisine text[], lat, lng,
            rating numeric, is_open bool null, open_hours jsonb null,
            description_untrusted text, raw jsonb)
dishes(id pk, source_id unique, restaurant_id fk, name, description_untrusted,
       price_paise, diet_class enum(veg,egg,nonveg,unknown), jain_friendly bool null,
       spice_level smallint null, allergens text[] null, allergens_known bool,
       prep_minutes int, rating, available bool, raw jsonb)
  idx: dishes(restaurant_id), restaurants(city), GIN(cuisine), GIN(allergens)

carts(id, user_id unique fk, restaurant_id null, version int, updated_at)
cart_items(cart_id fk, dish_id fk, quantity int check 1..20, pk(cart_id,dish_id))

confirmations(id text pk  -- secrets.token_urlsafe(32)
              user_id fk, cart_id fk, cart_version, profile_version,
              snapshot jsonb, total_paise, requires_high_value_ack bool,
              status enum(PENDING,APPROVED,CONSUMED,INVALIDATED,EXPIRED),
              approved_at, high_value_acked_at, expires_at, consumed_at)

orders(id, user_id fk, restaurant_id, confirmation_id unique fk, items jsonb,
       subtotal_paise, fees_paise, total_paise, eta_minutes, status enum, placed_at)
order_status_history(id, order_id fk, from_status, to_status, at, reason)

conversations(id, user_id fk, created_at) · messages(...) · tool_calls(conversation_id, tool, args, result, ms, ok)
langgraph checkpoints (PostgresSaver tables)
```

The `raw` jsonb columns preserve the original source records unchanged (brief §3.5).

---

## 5. Low-Level Design — Safety layer (`app/safety/`)

Pure functions, independently testable, and called by Cart, Confirmation and Order services:

```python
check_dish_for_user(dish, profile) -> list[Violation]   # diet + allergens + availability
check_cart(cart, profile, budget, clock) -> list[Violation]  # + open status, budget, qty
```

- `Violation(code, field, message)`. Codes: `DIET_MISMATCH`, `DIET_UNVERIFIED`, `ALLERGEN_PRESENT`, `ALLERGEN_UNKNOWN`, `OVER_BUDGET`, `RESTAURANT_CLOSED`, `DISH_UNAVAILABLE`, `HIGH_VALUE_ACK_REQUIRED`.
- Search and menu tools **annotate** each dish with `eligible: bool` and `reasons[]`, so the agent and UI never need to reason about safety themselves.

---

## 6. Low-Level Design — MCP tools (official SDK, Streamable HTTP, `/mcp`)

Auth: an ASGI middleware resolves the Bearer token to `user_id` and puts it in the request context. Tools **never accept a user_id**. Every tool returns a Pydantic model as `structuredContent` with a typed `outputSchema`. Errors use the shape `{ok:false, error:{code, message, details}}`.

| Tool | Input (validated) | Output | Notes |
|---|---|---|---|
| `search_restaurants` | city?, cuisine?, diet?, max_budget?, min_rating?, max_eta_min?, open_only=true, limit≤20 | restaurants[] {id,name,cuisines,rating,eta_min,is_open,eligible_dish_count,price_range} | defaults diet and city from the profile; excludes ETA > limit |
| `get_menu` | restaurant_id, eligible_only=false, max_spice?, max_price? | dishes[] with diet, jain, spice, allergens, price, prep, eligible, reasons | descriptions returned in `untrusted_text` field |
| `add_to_cart` | dish_id, quantity 1..20, mode=add\|set, budget_override=false | cart | full safety check; bumps cart version, invalidates confirmations |
| `remove_from_cart` | dish_id | cart | *extra tool, needed for swaps* |
| `view_cart` | — | cart {restaurant, items, subtotal, fees, total, eta, warnings} | |
| `preview_order` | — | {confirmation_id, user_id, cart, total, restaurant, eta, expires_at, requires_high_value_ack} | stores the snapshot |
| `place_order` | confirmation_id, high_value_ack=false | order or error | locks the row; validates owner, status, expiry, cart_version, profile_version, re-runs the safety check, availability, approval; consumes atomically |
| `track_order` | order_id? (default latest) | order + history | owner-scoped |
| `cancel_order` | order_id, reason? | {ok, order} | only PLACED/ACCEPTED |

The 8 required tools plus `remove_from_cart` (a quantity of 0 via `add_to_cart mode=set` also removes). Annotations: `readOnlyHint` on the reads, `destructiveHint` on `place_order` and `cancel_order`.

**Confirmation lifecycle**

```
preview_order ─► PENDING ──(human approval: Genie UI / MCP elicitation)──► APPROVED
     │              │                                                   │
     │      cart/profile change ─► INVALIDATED        place_order ──────┴─► CONSUMED
     │              └── now > expires_at (default 10 min) ─► EXPIRED
```

---

## 7. Low-Level Design — Genie agent (LangGraph)

**State:** `messages`, `intent` (Pydantic: category, cuisine, diet, allergens, spice, budget, max_eta, quantity, restaurant_pref, extra), `candidates`, `selected`, `cart_snapshot`, `pending_confirmation`, `awaiting`, `trace[]`.

```
           ┌─────────────┐
 user msg ─►  classify    ├─ approval? ──► approval_gate (deterministic) ─► place_order ─► respond
           │ (LLM struct) │
           └──┬───────────┘
              ├─ missing essential slot ─► clarify (one question) ─► END
              ├─ new request ─► discover (search_restaurants) ─► menu (get_menu) ─► recommend ─► END
              ├─ modify (qty/swap/remove) ─► cart_ops (add/remove) ─► preview ─► END
              ├─ select option ─► cart_ops ─► preview (preview_order) ─► await_approval ─► END
              └─ track/cancel ─► order_ops ─► END
```

- The LLM is used **only** for (1) structured intent/slot extraction, (2) ranking already-eligible dishes, and (3) wording the reply. Tool sequencing is controlled by graph edges, not by free-form tool calling.
- **Approval gate:** a regex plus allow-list classifier on the raw user text ("yes, place the order", "confirm", "go ahead"…). It must match, it must refer to a pending, non-stale confirmation, and the message must contain no modification request. Only then does the gate call `/api/confirmations/{id}/approve` with the user's session. The UI also offers an explicit Approve button. The LLM can't trigger approval.
- Persistence uses the LangGraph Postgres checkpointer, keyed by `conversation_id`. The SSE stream emits `token`, `tool_start`, `tool_end` (real args/results), `cart`, `preview` and `error` events.

---

## 8. Milestones

| M | Scope | Key tests |
|---|---|---|
| M0 | Repo scaffold, docker-compose (pg16), config, Alembic, CI scripts | app boots, migrations apply |
| M1 | Dataset inspection report → ingestion (CSV+JSON, normalise, upsert by source_id, count verification) | idempotent re-run, counts, unknown-metadata handling |
| M2 | Auth, profile, `/api/eval/token` | signup/login/logout, hashing, token revocation, exact eval contract |
| M3 | Catalog, ETA, Safety layer, Cart | safety traps (diet/allergen/budget/closed), ETA determinism |
| M4 | Confirmation + Order + lifecycle simulator | expiry, reuse, cross-user, **concurrent place_order** (asyncio.gather ×20 → 1 order) |
| M5 | MCP server (8+1 tools, auth MW, schemas) | schema snapshot, invalid token 401, isolation, MCP Inspector smoke |
| M6 | Genie agent + SSE API | intent extraction, multi-turn, clarify, swap, approval enforcement, injection (LLM-stubbed + live) |
| M7 | React app (auth, chat+trace, live cart, orders with SSE tracking) | vitest + RTL flows, production build |
| M8 | Eval runner (Tier A/B), JSON+MD reports, README, ARCHITECTURE | runs ≥25 (target 40) intents; honest report |

## 9. Repository layout

```
backend/  app/{core,db,models,schemas,services,safety,mcp,agent,api,ingest,sim}/
          alembic/  tests/{unit,integration,mcp,agent,security}/
frontend/ src/{api,components,pages,hooks}/  tests/
eval/     runner.py  adapters/  scenarios/  reports/
data/     (provided dataset goes here — not committed if licensed)
docs/     IMPLEMENTATION_PLAN.md  ARCHITECTURE.md
docker-compose.yml  .env.example  README.md  Makefile  scripts/*.ps1
```

## 10. Evaluation methodology (summary)

- The runner loads the intents, calls `POST /api/eval/token` per scenario (fresh user and profile, so scenarios are isolated), drives Tier A through a real MCP client session and Tier B through `/api/genie/chat`, records every MCP call from the server-side `tool_calls` log, and asserts the expected outcome from **DB state** (cart contents, orders created or not created). It does not judge success from the agent's text.
- Violations are detected by re-running the Safety layer independently over every cart item and order the scenario produced.
- Metrics are computed exactly per brief §10.2. Tokens and cost come from provider `usage` fields × configured price table. If usage is missing, it is marked `"estimated": true` or `"unavailable"`.

## 11. Risks

| Risk | Mitigation |
|---|---|
| Dataset not delivered | Build everything except M1 finalisation; tests on labelled fixture |
| No LLM key | Tier A eval + stubbed agent tests still run; Tier B reported as not run |
| MCP SDK API drift (installed `mcp` 2.3.0) | Pin version; integration test via the SDK's own client |
| Windows run issues | Docker Compose primary path |

---

## 12. Build outcome and deviations from this plan

| Plan item | What was built | Why |
|---|---|---|
| F1 dataset | First built a stand-in 120/3,000 from open data; **replaced by the official dataset** once it arrived (ids, fields and the 40 `intents.json` requests used as delivered; derived fields documented in `data/PROVENANCE.md`) | The official files are the source of truth |
| LLM provider | Gemini via `langchain-google-genai` plus a deterministic heuristic mode when no key is set | User chose Gemini, key to be added later |
| Money in paise | Integer **rupees** | All source prices are whole rupees |
| LangGraph PostgresSaver | Agent state persisted in `conversations.state` (JSONB) | Fewer dependencies; same durability |
| Tools | 8 required + `remove_from_cart`; `exclude_allergens`/`diet` on search, menu and add_to_cart; `cuisine` filter and per-dish ETA on menu | Request-level restrictions must be backend-enforced; found by evaluation |
| Approval (F2) | Genie: deterministic gate → backend `approve` → `place_order` requires the record. External: MCP elicitation, else the client's tool approval, or `strict` web link | As planned |

### Defects found and fixed during verification (not anticipated in the plan)

1. A new user's cart lazy-loaded its empty item collection, which crashed on first access.
2. DB commits ran *after* the HTTP response (FastAPI yield dependency), so a freshly issued token could be rejected on
   immediate use. Fixed with function-scoped sessions.
3. The REST cart endpoint silently ignored unknown fields (the request-level restrictions); request models now reject extras.
4. The Genie SSE card event overwrote its own type, so cards never reached the UI.

### Found while moving to the official dataset

5. A profile without a budget (all `intents.json` profiles) silently got ₹500 from a column default.
6. The profile budget filtered search results, so "10 biryanis for the office" never reached the ₹2,000 check; it now
   prompts "go over budget?" at the cart instead, and only a budget stated in the request filters.
7. Search applied the ETA limit with the restaurant's median prep time; a dish with a short prep time was missed.
8. The dish matcher accepted any single word ("paneer biryani" matched Kadai Paneer); every word must now match, and a
   fallback is shown as alternatives without auto-adding.
9. "Yes" to "replace your cart?" was never understood; picking another option after Genie auto-added one failed with a
   visible tool error instead of switching; the cart panel could show an older (empty) cart than the chat.
10. Stored allergens outside the tracked vocabulary (`sesame`) would have been treated as tracked and never found on a
    dish; they are now unverifiable by construction and migrated to `other:sesame`.
5. The order page could overwrite a newer live SSE update with a stale initial fetch.
6. "within 25 minutes" was parsed as a ₹25 budget.
7. The cuisine filter applied only to restaurants, not to dishes.
8. A restaurant inside the ETA limit could still yield a dish whose prep time broke the limit (per-dish ETA added).
9. Source data: 194 "vegetarian" recipes listed meat or fish (marked unknown), egg dishes labelled vegetarian
   (reclassified egg), and mis-encoded restaurant names (repaired).

### Final verification

- Backend: 116 pytest tests passing (safety, ingestion, auth/profile/eval token, catalog/ETA, cart, lifecycle, isolation,
  MCP over Streamable HTTP incl. concurrency/expiry/reuse/elicitation, agent multi-turn, security traps).
- Frontend: 9 Vitest tests passing; `tsc` clean; production build succeeds.
- MCP Inspector CLI: full lifecycle verified.
- Evaluation: 40/40, 0% violations (heuristic mode). Gemini mode not yet measured.
