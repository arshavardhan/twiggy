# Twiggy Genie — Architecture

## System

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

- **One path for commerce.** Genie doesn't call the database for commerce. It uses the same MCP tools as any external
  client, so whatever Genie can do, an MCP client can do, under the same checks.
- **Safety lives in the backend.** Every cart write, preview and placement runs `safety.py`. Tools return eligibility
  verdicts, so neither the LLM nor the UI decides what is safe.
- **The user comes from the token, per request.** Tools never take a user id, so one user can't act as another.

## Data model

| Table | Holds |
|---|---|
| `users`, `auth_tokens` | Email + Argon2 password hash; opaque session tokens stored as SHA-256 with expiry |
| `profiles` | Address, city, diet (`veg` / `jain` / `eggetarian` / `nonveg`), allergens, default budget, `version` |
| `restaurants` | Dataset fields (R001–R120), parsed opening hours, `accepting_orders`, untrusted description |
| `dishes` | Dataset fields (D0001–D3000): veg type, Jain flag, spice 0–5, allergens, price, prep time; `inferred_allergens` (fish from "Fish Fry") |
| `carts`, `cart_items` | One cart per user (may span restaurants), `version`, request-level restrictions |
| `confirmations` | `cnf_…` id, bound to user, cart version, profile version and a hash of the cart; status and expiry |
| `orders`, `order_status_history` | Item snapshot, totals, per-restaurant breakdown, unique `confirmation_id`, status timeline |
| `group_orders`, `group_items` | Shared-link group orders; each item keeps its owner's diet and allergens |
| `conversations`, `messages`, `tool_calls` | Genie state per chat, messages with tool trace, audit log of every MCP call |

Source records are kept verbatim (`raw`); derived fields are listed in `data/PROVENANCE.md`.

## Guardrails (in code)

| Rule | Enforcement |
|---|---|
| Diet | veg → veg only; jain → veg **and** Jain-friendly; eggetarian → veg or egg; unknown classification never passes a restricted diet |
| Allergens | Dataset tags plus synonyms ("nuts" → peanut + tree nut); missing allergen info counts as unsafe; allergens the data doesn't record (e.g. sesame) can't be verified, so no dish passes |
| Budget | Total including fees; a budget stated in the request filters search; the profile budget asks "go over budget?" before allowing more |
| Above ₹2,000 | Needs a second confirmation that restates the amount (`high_value_ack`) |
| Closed restaurants | Checked on add, on preview and again inside the `place_order` transaction |
| Prompt injection | Restaurant descriptions are returned only as `untrusted_description`; decisions use structured fields; the LLM can only produce a structured intent and can never approve an order |

## Why the confirmation id lives in code

An LLM can be talked into anything, including "the user already said yes". So approval can't depend on the model:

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

- The id is random (192 bits) and bound to the exact cart. Any change to the cart invalidates it, so a user never pays
  for something other than what they saw.
- `place_order` locks the rows, re-checks everything and consumes the id in one transaction. A unique constraint on
  `orders.confirmation_id` is the second guard: ten concurrent attempts produce exactly one order (tested).
- In Genie, "yes" is detected by a deterministic phrase check on the user's own message, not by the LLM. An id the
  model invents or reuses fails.

## How Genie decides to ask or act

LangGraph routes each turn; the graph, not the LLM, decides which tools run and in what order.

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

- **Act** when the request has something concrete: a dish, cuisine, budget, time or restaurant. Constraints are
  extracted (Gemini structured output, or the rule-based parser without a key) and applied as tool arguments.
- **Ask one question** when it doesn't ("something nice", or "make it two" with an empty cart). Genie asks at most once,
  then acts on the best reading.
- **Never act without approval:** every cart change produces a fresh preview, and Genie waits for "yes".
- **Don't guess silently:** if the exact dish or restaurant doesn't exist, Genie says so and shows alternatives without
  adding them.

## Order lifecycle, ETA and fees

- `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` (cancel only while PLACED or ACCEPTED). The simulator
  derives each step from the order time, prep time and ETA, and updates are pushed over SSE (`/api/orders/{id}/events`) to
  the Orders page and to the live order card in the Genie chat, which also posts each status change as a message.
- **ETA** = the dish's prep time + travel time (haversine distance × 1.3 road factor at 20 km/h), as the dataset
  README specifies. Search applies max-ETA per dish.
- **Fees** (the app's own; the dataset has none): delivery ₹25 + ₹6/km beyond 3 km, capped at ₹60, free above ₹499,
  per restaurant; platform fee ₹5 per order.

## Trade-offs

| Decision | Why | Cost |
|---|---|---|
| Genie uses MCP instead of calling services directly | One set of rules for every client; the web app proves the MCP server works | An extra hop per tool call (in-process on Vercel, so small) |
| The graph decides tool order; the LLM only extracts intent | Predictable, testable, injection-resistant | Less flexible than a free tool-calling agent for unusual requests |
| Rule-based parser as a fallback to Gemini | Works without a key and when the LLM is slow or down; reproducible evals | English and Hinglish phrasings outside the rules are understood less well |
| Opaque tokens in Postgres instead of JWTs | Real logout and revocation; the same token for REST and MCP | A database lookup per request |
| Unverifiable allergens block everything | Never presents a dish as safe without data | Users with untracked allergies get no suggestions |
| Token check cached for 30 s per instance | One chat turn checks the same token several times; each check was a database round trip | A logged-out token can still work for up to 30 s on another server instance (logout clears it on the instance that handled it) |
| Functions set to Vercel `sin1` (project setting), next to Neon `ap-southeast-1` | Each tool call makes dozens of queries; across the Pacific that was 5–10 s per call | Users far from Singapore wait slightly longer for the first byte |
| In-memory rate limits | Simple, no extra service | Per instance, not global, on serverless |
| One order for several restaurants | Matches how users think ("add this too") | Each restaurant delivers separately; the ETA is the slowest one |

## Evaluation

`backend/evals/run.py` creates a fresh user per scenario via `/api/eval/token` and runs all 40 dataset intents through
Genie. A scripted user answers follow-up questions. Results are judged from database state and the MCP audit log, with
a constraint checker independent of `safety.py`. It reports task success, violations by type, tool calls (failed,
repeated, unnecessary), latency percentiles and LLM tokens and cost.

**One failure and the fix:** #5 ("10 paneer biryanis for the office", ₹400 profile budget) failed on the first run on
this dataset, because the profile budget filtered out every option before the ₹2,000 check could happen. The fix was a
policy change: only a budget stated in the request filters search, while the profile budget triggers a question.

## Repository map

```
backend/app/       config · models · safety · security · services/ · mcp_server.py · agent/ · api/ · ingest.py
backend/alembic/   migrations 0001–0004      backend/tests/  pytest      backend/evals/  run.py, smoke.py
frontend/src/      api/ · components/ · pages/ · hooks/ (voice) · test/
data/              official dataset + PROVENANCE.md        reports/  eval reports        docs/  deploy guide, plan
```
