# Deploying SQL Agent

*This project's [ARCHITECTURE.md](ARCHITECTURE.md) scopes out "production hardening" on
purpose — the deliverable was understanding agent workflows, not shipping a product.
This doc is what changes if you want a real, publicly reachable URL anyway.*

## What has to change from local dev

| Local dev | Cloud deployment | Why |
| --- | --- | --- |
| Local Homebrew Postgres | Managed Postgres (Neon) | Nothing else is reachable from a hosted backend |
| `LLM_PROVIDER=ollama` | `LLM_PROVIDER=gemini` | Ollama needs a local model server; no free host runs one for you |
| CORS hardcoded to `localhost:5173` | `FRONTEND_ORIGINS` env var | Already fixed in this change — see below |
| In-memory chat sessions | Still in-memory | Known limitation, carried forward — see **Limitations** |

Everything else — the agent graph, the guard, the two-role DB safety model — is
already environment-agnostic; it just needs real connection strings and keys.

### Code change made for this

`api/main.py` read CORS origins from a hardcoded `localhost:5173` list, which
would silently block a deployed frontend. It now reads
[sqlagent/config.py](backend/sqlagent/config.py)'s `frontend_origin_list`, driven by a new
`FRONTEND_ORIGINS` env var (comma-separated). Nothing else in the backend or
frontend needs to change — the SSE streaming (`StreamingResponse` in
[api/routes/chat.py](backend/api/routes/chat.py)) and the DB role split already work the same
way remotely as they do locally.

## 1. Database — Neon (free tier)

Neon over Supabase/RDS here because it's plain Postgres with no extra
platform-specific layer (no RLS model to work around) and its free tier needs
no credit card.

1. Create a project at neon.tech → note the **owner** connection string it
   gives you (this is your `HRDB_OWNER_DSN` — the role that runs migrations).
2. Run the three migration files against it from your machine:
   ```bash
   cd backend
   psql "$NEON_OWNER_DSN" -v ON_ERROR_STOP=1 -f db/001_schema.sql
   psql "$NEON_OWNER_DSN" -v ON_ERROR_STOP=1 -f db/002_roles.sql
   psql "$NEON_OWNER_DSN" -v ON_ERROR_STOP=1 -f db/003_seed.sql
   ```
   (`db/rebuild.sh` assumes a local trust-auth Postgres and `createdb` — it
   doesn't apply here; running the three files directly is the remote
   equivalent. None of them use `COPY` or extensions, so they're portable
   as-is.)
3. `002_roles.sql` creates `sql_agent` with a hardcoded dev password
   (`agent_dev_pw`). For a public deployment, change that before running the
   file, or rotate it after:
   ```sql
   ALTER ROLE sql_agent PASSWORD 'something-generated-and-private';
   ```
4. Build `HRDB_AGENT_DSN` from the same host/db as the owner DSN, swapping in
   `sql_agent` and its password. Keep `sslmode=require` (Neon requires TLS;
   its connection strings already include this).

## 2. Backend — Render (or Railway)

Either works; Render's free web service tier is used here as the concrete
example. No Dockerfile needed — Render's native Python runtime builds from
`pyproject.toml` directly.

1. New **Web Service** → point at this repo, root directory `backend`.
2. Build command:
   ```bash
   pip install uv && uv sync --frozen
   ```
3. Start command:
   ```bash
   uv run uvicorn api.main:app --host 0.0.0.0 --port $PORT
   ```
4. Environment variables:
   | Key | Value |
   | --- | --- |
   | `HRDB_OWNER_DSN` | Neon owner connection string |
   | `HRDB_AGENT_DSN` | Neon `sql_agent` connection string |
   | `LLM_PROVIDER` | `gemini` |
   | `GEMINI_API_KEY` | your key |
   | `GEMINI_MODEL` | `gemini-2.5-flash` (or current equivalent) |
   | `FRONTEND_ORIGINS` | your Vercel URL, once you have it (step 3) |
   | `MAX_ROWS`, `STATEMENT_TIMEOUT_MS` | same as `.env.example` |

   Render's free tier spins the service down after ~15 min idle; the first
   request after that takes ~30–50s to wake up. Fine for a demo link, worth
   knowing before you share it.

## 3. Frontend — Vercel

1. Import the repo, root directory `frontend`, framework preset **Vite**.
2. Environment variable: `VITE_API_BASE` = your Render backend's public URL
   (no trailing slash).
3. Deploy. Then go back to Render and set `FRONTEND_ORIGINS` to the Vercel
   URL it gives you, so CORS allows it.

## Limitations carried into production as-is

These are pre-existing, acknowledged tradeoffs in the code (not new ones from
deploying) — worth knowing, not worth fixing unless you need them:

- **Sessions are in-memory** ([api/sessions.py](backend/api/sessions.py)) — a single process,
  no TTL eviction. A Render restart or redeploy drops every open
  conversation, and this won't work correctly if you ever scale to more than
  one instance (each would have its own session map).
- **No auth** — anyone with the URL can query the HR database through the
  agent. The three safety layers (role grants, AST guard, statement
  timeout/row caps) stop destructive or runaway queries, not unauthorized
  *access*.
- **Gemini free tier rate limits** — switching `LLM_PROVIDER` from `ollama`
  to `gemini` removes the local-model fallback; under load you'll hit the
  free tier's request caps.

None of these block a working public demo — they're the reason this stays a
demo rather than a product.
