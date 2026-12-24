# Deploying Twiggy Genie to Vercel

One Vercel project serves both parts with **Vercel Services** (`vercel.json`):

| Path | Service | What runs |
|---|---|---|
| `/api/*`, `/mcp`, `/docs` | `api` (`backend/`, FastAPI on the Python runtime) | REST API, Genie agent, MCP server |
| everything else | `web` (`frontend/`, Vite static build) | React app (SPA fallback to `index.html`) |

Same domain for both, so no CORS setup. The database is Postgres on **Neon** (Vercel Marketplace).

What changes automatically on Vercel (`VERCEL=1` is set by the platform):

- **MCP runs stateless:** any function instance can answer any request. MCP elicitation needs a session, so external
  clients approve orders through their own tool-approval prompt; Genie's deterministic approval gate is unchanged.
- **Genie calls `/mcp` in-process** (same app object, same auth and audit path), so there's no internal URL to configure.
- **No background simulator:** order status advances on read (`track_order`, order pages, the live stream), using the
  same deterministic timeline.
- **The live order stream** ends after 4 minutes (functions are capped at 300 s on Hobby); the page reconnects by itself.
- **The DNS-rebinding host check is off** for `/mcp` (public hostname). Every MCP request still needs a bearer token.

---

## Step by step

### 0. Before you push anything

1. Make sure your Gemini key is **only** in `.env` and not in `.env.example` or any other file.
2. Since earlier keys were pasted into chat and into the template, **create a new key** in Google AI Studio and revoke
   the old ones.
3. Check `git status` shows no `.env` (it is in `.gitignore`).

### 1. Push the repository to GitHub

```powershell
cd "C:\Users\dumpa\python\Twiggy Genie Stack"
git init
git add .
git status            # .env must NOT be listed
git commit -m "Twiggy Genie"
git branch -M main
git remote add origin https://github.com/<you>/twiggy-genie.git
git push -u origin main
```

### 2. Create the Vercel project

1. vercel.com → **Add New → Project** → import the GitHub repository.
2. Keep **Root Directory** as the repository root (where `vercel.json` is). Vercel reads the `services` block and
   builds `frontend/` and `backend/` separately.
3. **Don't deploy yet** if it offers to; add the database and variables first (a deploy without a database just
   fails health checks; nothing breaks permanently).

### 3. Add the database (Neon)

1. In the project: **Storage → Create / Connect Database → Neon** (Marketplace) → create a database and connect it to
   the project for **Production** (and Preview if you want).
2. In **Settings → Environment Variables** you should now see `DATABASE_URL` (pooled; the app uses this) and
   `DATABASE_URL_UNPOOLED` (direct; use for migrations).

### 4. Create the schema and load the data (once, from your PC)

Copy the **`DATABASE_URL_UNPOOLED`** value (Neon dashboard → Connection details, or reveal it in Vercel), then:

```powershell
.\scripts\vercel-db-setup.ps1 "postgresql://...neon.tech/neondb?sslmode=require"
```

**Check it any time** (no credentials are printed; exit code 0 = ready):

```powershell
.\scripts\verify-neon.ps1                          # the database in .env
.\scripts\verify-neon.ps1 "<DATABASE_URL_UNPOOLED>" -Fix   # migrate + load the dataset if needed
```

`vercel-db-setup.ps1` runs `alembic upgrade head` (migrations 0001–0004) and loads the official 120 restaurants / 3,000 dishes with
`--reset`. Re-running is safe. **If you deployed before the switch to the official dataset, run it again:** migration
0003 renames stored allergens to the dataset's names and `--reset` replaces the old catalogue (old carts and orders that
point at removed dishes are cleared). Test fixtures are never loaded into production.

### 5. Set environment variables (Settings → Environment Variables, Production)

| Name | Value | Notes |
|---|---|---|
| `DATABASE_URL` | (set by the Neon integration) | pooled URL; `sslmode` and pooler options are handled by the app |
| `GEMINI_API_KEY` | your **new** key | omit to run Genie in heuristic mode |
| `TWIGGY_GEMINI_MODEL` | `gemini-3.5-flash-lite` | the model your key verified with `check_llm` |
| `TWIGGY_EVAL_TOKEN_ENABLED` | `true` | required: the brief's automated tests call `POST /api/eval/token` (rate-limited per IP) |
| `TWIGGY_FRONTEND_URL` | `https://<your-app>.vercel.app` | used in MCP strict-approval links |

Not needed on Vercel: `TWIGGY_CORS_ORIGINS` (same origin), `TWIGGY_MCP_INTERNAL_URL`, `TWIGGY_CLOCK_START`
(leave unset so opening hours follow real Indian time).

### 6. Deploy

**Deployments → Redeploy** (or push a commit). Watch the build log for both services (`web`, `api`).

CLI alternative:

```powershell
npm i -g vercel
vercel login
vercel link                     # choose the project
vercel env add GEMINI_API_KEY production
vercel --prod
```

### 7. Verify the live deployment

1. `https://<your-app>.vercel.app/api/health` → `"ok": true`, `"restaurants": 120`, and `llm.status: "ok"` once
   Gemini has answered (`"not configured"` if no key).
1b. Run the smoke test against the live site — health, official catalogue, web app, MCP auth, a Genie order from
   two restaurants (not placed), the peanut-allergy check and streaming:
   `.\scripts\smoke.ps1 https://<your-app>.vercel.app` (add `-Place` to also place and cancel one real order).
2. Open the site → sign up (city Delhi) → ask Genie *"Order something spicy under ₹300 that arrives in 30 minutes,
   no peanuts, I'm vegetarian"* → confirm → check **Orders**.
3. MCP:
   ```powershell
   $t = (Invoke-RestMethod -Method Post https://<your-app>.vercel.app/api/eval/token -ContentType 'application/json' `
         -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}').token
   npx @modelcontextprotocol/inspector --cli https://<your-app>.vercel.app/mcp --transport http `
       --header "Authorization: Bearer $t" --method tools/list
   ```
4. Optional: run the evaluation against production (it creates eval users and a few real orders; results depend on
   the real time of day, since the fixed evaluation clock applies only to the local script):
   `cd backend; $env:TWIGGY_DATABASE_URL="<unpooled url>"; .\.venv\Scripts\python -m evals.run --base-url https://<your-app>.vercel.app`

---

## Things to know

- **Region: keep the API next to the database.** Set Vercel → Project → Settings → Functions → Function
  Region to Singapore (`sin1`), the same place as the Neon database (`ap-southeast-1`). Each Genie step makes dozens of small queries, so with the API in
  Washington DC (Vercel's default `iad1`) every step took 5–10 s. If your Neon project is in another region, pick the
  matching Vercel region instead. A new deployment is needed for the change to apply.
- **Vercel plan:** Hobby is for personal, non-commercial use; use Pro for a commercial deployment. Pro also allows
  longer functions (`maxDuration` up to 800 s).
- **Preview deployments** get their own Neon branch if you enable it; run step 4 against that branch or previews will
  have an empty catalogue.
- **Rate limiting** (eval token, login, sign-up) is in-memory per function instance. Keep the eval token enabled
  while the submission is graded; add a Vercel Firewall rate-limit rule if you need a global limit.
- **Cold starts:** the first request after idle loads Python and LangChain (a few seconds). Later requests are fast.
- **Gemini overload:** if the model returns 503/504 twice in a row, Genie uses its rule-based parser for 60 s
  instead of waiting; answers keep coming, just without the LLM.
- **Docker remains an option** (`docker compose up --build`) if you'd rather host on a VM, Railway, Render or Fly.io.
  That keeps stateful MCP with elicitation and the background simulator.

## Verified in this build

- `vercel dev --local` (Vercel CLI 69.7) built and ran both services from `vercel.json`, with requests checked through
  Vercel's router: health, SPA deep links, `/mcp` (401 without a token, 9 tools with one), a Genie order flow over
  in-process MCP, and streaming chat events.
- 123 backend tests, including `tests/test_serverless.py`: a real server in serverless mode doing stateless MCP,
  in-process Genie, a public Host header, and the approval gate.
- Not done here: an actual `vercel --prod` deployment (needs your Vercel account) and a Neon connection.
