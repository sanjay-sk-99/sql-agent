# Deploying SQL Agent

*This project's [ARCHITECTURE.md](ARCHITECTURE.md) scopes out "production hardening" on
purpose — the deliverable was understanding agent workflows, not shipping a product.
This doc is what changes if you want a real, publicly reachable URL anyway.*

## Target: self-hosted on a Docker-capable box (Instabox)

Verified against an actual Instabox machine (Debian 13, Docker 29, 8GB RAM /
4 vCPU / 20GB disk): it has a public IP, but **inbound ports aren't reachable
directly** — the platform requires using its dashboard's "Publish port"
feature, which proxies one container's port to a public HTTPS URL (handling
TLS for you). Confirmed by testing: binding nginx to host port 80 and
curling the box's raw IP got no response until a port was published.

This setup is genuinely better than a managed-services split (see
**Alternative** below) because the box has real, dedicated RAM: you can run
**Ollama** on it instead of switching to Gemini, which matches this
project's original "no paid API keys" design decision instead of working
around it.

### Stack

Everything runs via `docker-compose.yml` at the repo root:

| Service | Image/build | Published? |
| --- | --- | --- |
| `db` | `postgres:17-alpine`, schema+roles+seed auto-applied via `docker-entrypoint-initdb.d` | No — internal only |
| `ollama` | `ollama/ollama`, model cached in a volume | No — internal only |
| `backend` | built from [backend/Dockerfile](backend/Dockerfile) | Yes — via Instabox |
| `frontend` | built from [frontend/Dockerfile](frontend/Dockerfile), static build served by nginx | Yes — via Instabox |

### Code/config added for this

- [backend/Dockerfile](backend/Dockerfile), [backend/.dockerignore](backend/.dockerignore)
- [frontend/Dockerfile](frontend/Dockerfile) (multi-stage: `npm run build` → nginx), [frontend/nginx.conf](frontend/nginx.conf), [frontend/.dockerignore](frontend/.dockerignore)
- [docker-compose.yml](docker-compose.yml) wiring the four services together
- [.env.deploy.example](.env.deploy.example) — the compose-level env file (separate from `backend/.env.example`, which is for running the backend directly on bare metal)
- `FRONTEND_ORIGINS` env var in [backend/sqlagent/config.py](backend/sqlagent/config.py) and [backend/api/main.py](backend/api/main.py) — CORS was hardcoded to `localhost:5173`, which would've silently blocked the deployed frontend

Nothing else changes: the agent graph, the AST guard, the two-role DB safety
model, and the Ollama client (`sqlagent/llm.py`'s `OllamaClient` already
respects the `OLLAMA_HOST` env var, which here points at the `ollama`
service's hostname on the compose network) all work the same as local dev.

### Steps

1. **Edit the seed password.** `backend/db/002_roles.sql` hardcodes
   `sql_agent`'s password as `agent_dev_pw`. It only runs once, against a
   fresh `pgdata` volume, so change it there now:
   ```sql
   CREATE ROLE sql_agent LOGIN PASSWORD 'something-generated-and-private';
   ```
2. **Set up the env file.**
   ```bash
   cp .env.deploy.example .env
   # fill in POSTGRES_PASSWORD and SQL_AGENT_PASSWORD (matching step 1)
   # leave VITE_API_BASE and FRONTEND_ORIGINS blank for now
   ```
3. **Bring up the backend first** (frontend needs its URL to build against):
   ```bash
   docker compose up -d --build db ollama backend
   docker compose exec ollama ollama pull qwen2.5-coder:3b
   ```
4. In the Instabox dashboard, **Publish port 8000** → copy the HTTPS URL it
   gives you.
5. **Build the frontend against that URL:**
   ```bash
   # set VITE_API_BASE in .env to the URL from step 4
   docker compose up -d --build frontend
   ```
6. **Publish port 8080** in the dashboard → copy that URL too.
7. **Close the loop on CORS:**
   ```bash
   # set FRONTEND_ORIGINS in .env to the URL from step 6
   docker compose up -d backend   # env-only change, no rebuild needed
   ```
8. Open the frontend's published URL. Ask it a question.

Clean up the `porttest` container used to verify reachability earlier —
`docker rm -f porttest` — it's not part of the stack.

### Limitations carried into production as-is

Pre-existing, acknowledged tradeoffs in the code, not new ones from
deploying:

- **Sessions are in-memory** ([backend/api/sessions.py](backend/api/sessions.py)) — one process,
  no TTL eviction. Restarting the `backend` container drops every open
  conversation.
- **No auth** — anyone with the published URL can query the HR database
  through the agent. The three safety layers (role grants, AST guard,
  statement timeout/row caps) stop destructive or runaway queries, not
  unauthorized *access*.
- **Single instance, single box** — if Instabox's lab environment resets or
  evicts the machine, everything (including the Postgres volume) goes with
  it. Fine for a demo link; not a backup strategy.

## Alternative: managed services (Neon + Render + Vercel)

If a Docker-capable box with public reachability isn't available, the same
app can be split across three free-tier managed services instead — at the
cost of losing Ollama (no free host runs a persistent local model for you,
so `LLM_PROVIDER` becomes `gemini`) and taking on Render's cold starts.

### 1. Database — Neon (free tier)

1. Create a project at neon.tech → note the **owner** connection string
   (this is your `HRDB_OWNER_DSN` — the role that runs migrations).
2. Run the three migration files against it from your machine:
   ```bash
   cd backend
   psql "$NEON_OWNER_DSN" -v ON_ERROR_STOP=1 -f db/001_schema.sql
   psql "$NEON_OWNER_DSN" -v ON_ERROR_STOP=1 -f db/002_roles.sql
   psql "$NEON_OWNER_DSN" -v ON_ERROR_STOP=1 -f db/003_seed.sql
   ```
   (`db/rebuild.sh` assumes a local trust-auth Postgres and `createdb` — it
   doesn't apply here. None of the three files use `COPY` or extensions, so
   they're portable as-is.)
3. Change `sql_agent`'s hardcoded dev password before or after running
   `002_roles.sql`:
   ```sql
   ALTER ROLE sql_agent PASSWORD 'something-generated-and-private';
   ```
4. Build `HRDB_AGENT_DSN` from the same host/db, swapping in `sql_agent` and
   its password. Keep `sslmode=require` (Neon's connection strings already
   include this).

### 2. Backend — Render (or Railway)

No Dockerfile needed for this path — Render's native Python runtime builds
from `pyproject.toml` directly.

1. New **Web Service** → this repo, root directory `backend`.
2. Build command: `pip install uv && uv sync --frozen`
3. Start command: `uv run uvicorn api.main:app --host 0.0.0.0 --port $PORT`
4. Environment variables:
   | Key | Value |
   | --- | --- |
   | `HRDB_OWNER_DSN` | Neon owner connection string |
   | `HRDB_AGENT_DSN` | Neon `sql_agent` connection string |
   | `LLM_PROVIDER` | `gemini` |
   | `GEMINI_API_KEY` | your key |
   | `GEMINI_MODEL` | `gemini-2.5-flash` (or current equivalent) |
   | `FRONTEND_ORIGINS` | your Vercel URL, once you have it |
   | `MAX_ROWS`, `STATEMENT_TIMEOUT_MS` | same as `.env.example` |

   Render's free tier spins down after ~15 min idle — first request after
   that takes ~30-50s to wake up.

### 3. Frontend — Vercel

1. Import the repo, root directory `frontend`, framework preset **Vite**.
2. Environment variable: `VITE_API_BASE` = your Render backend's public URL.
3. Deploy, then set Render's `FRONTEND_ORIGINS` to the Vercel URL it gives
   you so CORS allows it.

Same limitations apply (in-memory sessions, no auth), plus Gemini's free
tier rate limits under load.
