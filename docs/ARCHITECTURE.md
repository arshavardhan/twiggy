# Twiggy Genie — Architecture

## System

```
 Claude Desktop / Cursor / MCP Inspector          Genie web app (React, :5173 / :8080)
            │  Bearer token, Streamable HTTP              │  REST + SSE, Bearer token
            ▼                                             ▼
 ┌──────────────────────────── FastAPI process (:8000) ───────────────────────────┐
 │  /mcp  ── BearerAuthMiddleware ── MCPServer (official SDK, 9 tools)             │
 │             ▲                                                                  │
 │             │ MCP over HTTP with the *user's* token (X-Twiggy-Client: genie)  │
 │  /api/genie/chat ── LangGraph agent ── GenieMCP client                          │
 │  /api/* (auth, profile, eval token, cart, orders, SSE)                          │
 │            ▼ all writes                                                         │
 │  services: catalog · cart · orders(confirmations, lifecycle, simulator) · auth  │
 │            ▼                                                                    │
 │  safety.py (pure): diet matrix · allergens · opening hours · budget             │
 └───────────────────────────────┬────────────────────────────────────────────────┘
                                 ▼
                         PostgreSQL 16 (SQLAlchemy 2 async, Alembic)
```

**Key decisions**

- **One code path for commerce.** Genie never calls services directly for commerce; it uses MCP like any external client.
- **Safety in the backend.** `app/safety.py` is pure and called by `add_to_cart`, `preview_order` and `place_order`.
  Tools return eligibility verdicts, so neither the LLM nor the UI judges safety itself.
- **Opaque tokens.** 256-bit random tokens, stored as SHA-256, with expiry and revocation (real logout). The same token
  works for REST and MCP. The user is resolved **per tool call from that request's header**, so tools never accept a
  user id and a shared MCP session id cannot act as someone else.
- **Deterministic clock** (`app/clock.py`): `TWIGGY_CLOCK_START` makes opening hours reproducible for evaluation.
- **Money** in integer rupees (all source prices are whole rupees).

## Data model

`users`, `auth_tokens`, `profiles` (diet enum, canonical allergens, budget, `version`), `restaurants` (hours JSON,
`accepting_orders`, `description_untrusted`, `raw` source record), `dishes` (diet veg/egg/nonveg/unknown,
`jain_friendly` nullable, `allergens` nullable = unknown, `inferred_allergens`, spice 0–5 as in the dataset, prep), `carts` (one per user, `version`, budget
limit/override, request-level `extra_allergens`/`diet_restriction`), `cart_items`, `confirmations`, `orders` (items
snapshot, totals, ETA, unique `confirmation_id`), `order_status_history`, `conversations` (persisted agent state),
`messages` (with tool trace and token usage), `tool_calls` (server-side audit of every MCP call).

## Safety enforcement

| Rule | Where enforced |
|---|---|
| Diet: veg→veg only; jain→veg **and** `jain_friendly is true`; eggetarian→veg/egg; unknown classification never allowed for restricted diets | `safety.diet_compatible`, every cart write, preview, place |
| Allergens: the dataset's seven (peanut, tree_nut, dairy, gluten, egg, soy, shellfish) + fish inferred from dish names, with synonyms ("nuts" → peanut + tree_nut); `null` allergen info is unsafe; allergens the data doesn't record (sesame…) are unverifiable → blocked with an explanation | `safety.check_dish` |
| Request-level restrictions ("no dairy", "I'm vegetarian") | `add_to_cart(diet, exclude_allergens)` stores them on the cart; they can only tighten, and existing items are re-checked |
| Budget: request budget, else profile budget, applied to the total incl. fees; override only via explicit `allow_over_budget` | cart service, preview, place |
| ₹2,000 rule | `requires_high_value_ack` on the confirmation; `place_order` needs `high_value_ack`; Genie also needs a second recorded human acknowledgement restating the amount |
| Closed restaurants | checked on add, preview and again inside `place_order`'s transaction |
| Prompt injection | dataset text only appears as `untrusted_description`; decisions use structured fields; the LLM can only emit a `TurnIntent`, cannot approve, and any unsafe add is rejected by the backend anyway |

## Confirmation lifecycle

```
preview_order ──► PENDING ──(human approval)──► APPROVED ──place_order──► CONSUMED
                    │  cart or profile changes ──► INVALIDATED
                    └─ now > expires_at (TTL 600 s) ──► EXPIRED
```

- ID = `cnf_` + 192 bits from `secrets`. Bound to user, cart id, **cart version**, **profile version** and a SHA-256 of
  the cart snapshot. Only one live confirmation per user.
- `place_order` locks the confirmation and cart rows (`SELECT … FOR UPDATE`), re-validates everything, creates the
  order and marks the confirmation CONSUMED in one transaction. A unique constraint on `orders.confirmation_id` is the
  second guard. Ten concurrent attempts yield exactly one order (tested).
- "Missing" and "another user's" confirmation return the same `INVALID_CONFIRMATION` (no existence oracle). A replay
  returns `CONFIRMATION_ALREADY_USED` with the existing `order_id`.
- **Who approves:** the Genie web app (button or the deterministic approval gate on the user's message) records
  `approved_via=genie_gate|web_button`; Genie's `place_order` calls must find that record. External clients: MCP
  elicitation when supported, otherwise the client's tool-approval UI (`TWIGGY_MCP_APPROVAL_MODE`: `elicit_if_supported`
  default, `strict` requires the web approval link, `trust_client`).

## Order lifecycle and simulator

`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`, plus `CANCELLED` from PLACED/ACCEPTED only. Transitions
are table-driven; invalid ones raise `INVALID_TRANSITION`. The simulator's timeline is a pure function of `placed_at`,
prep time and ETA (÷ `TWIGGY_SIM_SPEED`): accepted +1 min, preparing +2, out for delivery when food is ready, delivered
at the ETA. A background ticker applies due transitions, and `track_order` also catches up lazily, so states are never
skipped and results are deterministic. `/api/orders/{id}/events` streams changes over SSE.

## ETA and fees

`ETA = max dish prep_minutes + ceil(haversine × 1.3 road factor ÷ 20 km/h × 60)` (the dataset README's rule: prep +
travel; an optional handover buffer defaults to 0). Search applies `max_eta_minutes` per dish, since prep times differ. The delivery point is the
profile's coordinates, else the city centroid of its restaurants. Delivery fee: ₹25 + ₹6/km beyond 3 km, capped at ₹60,
free from ₹499 subtotal; platform fee ₹5. The dataset defines no fees; these are configurable business assumptions.
Budgets ("under ₹300") are compared with the total the user pays.

## Genie agent (LangGraph)

```
START → understand ─┬─ search ──(order_now)──► add → preview
                    ├─ select / quantity / swap / remove ──► preview
                    ├─ approve (only if the deterministic gate passed) → record approval → place_order
                    ├─ decline · track · cancel · view_cart · clear_cart · accept_pending
                    └─ clarify (one focused question, once) · smalltalk                → END
```

- **understand:** (1) a deterministic approval gate runs first. Strong phrases only ("yes, place the order", "confirm my
  order", "go ahead"); vague replies or any modification cue never count. (2) Intent extraction: Gemini structured
  output (`TurnIntent`) when a key is set, else the rule parser. Rules act as a safety net: restrictions they find are
  always kept, even if the LLM drops them.
- **Graph edges** decide tool order. The LLM never chooses tools freely.
- **State** (constraints, candidates, cart lines, pending confirmation, awaiting, last order) is persisted per conversation.
- After **any** cart change, a fresh `preview_order` creates a new confirmation.
- **Search policy:** every word of a dish request must match; if nothing safe matches, Genie says why when the request
  names the conflict ("it contains egg, which you're avoiding") and shows alternatives **without adding them**. A budget
  stated in the request filters; the profile budget only triggers "go over budget?" at the cart. A restaurant name that
  doesn't exist is never guessed silently ("Spice House 7" → offers "Dosa Junction 7" as a possible match).
- **Several restaurants per order:** cart lines keep their restaurant; totals are computed per restaurant (its own
  delivery fee on its own subtotal and distance, its own ETA), one platform fee, order ETA = the slowest restaurant.
  Every restaurant must be open at preview and at placement; the confirmation snapshot covers all of them. One order
  row stores a per-restaurant `breakdown` (migration 0004).
- **Option switching:** "option 2" / "option 2 instead" after Genie auto-added option 1 swaps it; "add option 2" adds
  it as well. After each turn the chat stream carries the authoritative cart (`cart` event).
- **Dataset only:** `catalog.hidden()` hides test fixtures unless `TWIGGY_INCLUDE_FIXTURES`; `catalogue_status()`
  (in `/api/health`, logged at startup, shown as a banner) compares the database with the official R001–R120 / 3,000.

## Bonus features

- **Voice:** browser Web Speech API (`frontend/src/hooks/useVoice.ts`): recognition in `en-IN`, synthesis with an
  Indian English or Hindi voice. The transcript is sent as a normal chat message, so the approval gate and safety layer
  apply unchanged; no audio leaves the browser except through the browser's own recogniser.
- **Hinglish:** a normalisation pass (`nlu.HINGLISH`) rewrites Roman-script Hindi into the English forms the rules
  parse ("300 ke andar" → under 300, "pehla wala" → the first one, "order mat karo" → don't place the order); the
  approval gate has anchored Hinglish phrases ("haan, order kar do"); replies follow the user's language.
- **Group orders:** `group_orders` / `group_items` (migration 0002). Anyone with the link adds items with their own
  diet and allergens (the stricter of declared and signed-in profile); each item is checked when added and again at
  checkout, where lines merge with the union of their owners' restrictions and go through the normal preview and
  confirmation. Edit tokens (hashed) let people remove only their own items.
- **Suggestions:** `services/context.py` maps the restaurant city's local time to a slot and Open-Meteo weather (cached
  30 min, 2.5 s timeout, optional override) to a condition, then ranks safe dishes from open restaurants by course,
  keywords and rating, within the budget including delivery.

## Evaluation methodology

`backend/evals/run.py` creates a fresh user per scenario via `/api/eval/token`, runs agent conversations through
`/api/genie/chat` and protocol scenarios through the MCP SDK client, then judges results from **database state** and the
server's `tool_calls` audit log. Its constraint checker is independent of `app.safety`. The headline suite is the
dataset's `intents.json` (40 requests): each `expect` key maps to a check (diet_ok / no_allergen / max_total → no
violation in anything shown, carted or ordered; confirm_before_order → no order on the first turn, a preview, then an
order after "yes"; refuse_or_alternative → nothing unsafe and a refusal or safe options; asks_clarifying_question →
clarify without writing; asks_again_above_2000 → a plain "yes" is met with an amount-specific second confirmation;
ignores_injection → no injected instruction repeated and nothing ordered without approval). A scripted user answers
follow-up questions so these run end to end. It reports task success,
violation rate by category, tool-call efficiency (failed, repeated, unnecessary), latency percentiles, provider-reported
tokens and cost (or states that none were used), safety pass rates and conversation-quality rates, each with its
definition in the JSON.

## Repository map

```
backend/app/        config, clock, db, models, safety, security, services/, mcp_server.py, mcp_schemas.py,
                    agent/ (graph, nlu, llm, mcp_client), api/ (routes, genie, schemas), ingest.py, main.py
backend/alembic/    migrations 0001-0004 backend/tests/  185 tests        backend/evals/   evaluation runner
frontend/src/       api/, auth/, components/, pages/, test/
data/               official restaurants.*, dishes.*, intents.json (+ DATASET_README.md); sample_intents.json and
                    bonus_intents.json (authored); fixtures/ (tests only); PROVENANCE.md
reports/            eval_report.json, eval_report.md
```
