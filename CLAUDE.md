# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A natural-language → SQL agent that answers plain-English questions about an
HR Postgres database. It's a learning project — the deliverable is
understanding agent-workflow design (LangGraph state machines, tool-vs-node
boundaries, defense-in-depth safety for LLM-generated SQL), not a shippable
product. Every architectural choice is justified by a measurable failure it
fixes; see `ARCHITECTURE.md` for the original design rationale and
`CHALLENGES.md` for the running log of what was actually built and why
(`CHALLENGES.md` is intentionally gitignored — read it directly, it won't
show up in `git log`).

Two folders: `backend/` (Python, uv-managed, the agent/CLI/API) and
`frontend/` (React/Vite, the web UI). All backend commands below run from
`backend/`.

## Commands

```bash
# Before anything: two services must be up
pg_isready                                   # Postgres
pgrep -f "ollama serve" || ollama serve &    # local LLM fallback

cd backend
./db/rebuild.sh                              # drop + rebuild hrdb from scratch, idempotent

uv run ask.py "how many people work in Sales?"      # Phase 2 agent (default)
uv run ask.py "..." --baseline                      # Phase 1 naive single-shot, for comparison
uv run ask.py "..." --provider gemini               # use Gemini instead of local Ollama
uv run ask.py --chat                                # interactive multi-turn session

uv run pytest                                # 83 tests, no DB/model needed
uv run pytest tests/test_guard.py            # one file
uv run pytest tests/test_guard.py::test_name -v   # one test

uv run python evals/run.py agent    ollama   # score the agent (6/6)
uv run python evals/run.py baseline ollama   # score the naive baseline (1/6)

# Web UI — two servers, both must be up
uv run uvicorn api.main:app --reload --port 8000   # FastAPI + SSE, from backend/
cd frontend && npm install && npm run dev           # React, http://localhost:5173
```

Docker deploy (production target, not needed for local dev — see
`DEPLOYMENT.md`): `docker compose up -d --build db ollama backend frontend`
from the repo root.

## Architecture

**Topology.** A constrained LangGraph state machine, deliberately *not* an
open ReAct loop:

```
route → retrieve_schema → draft_sql → guard → policy → execute → explain → END
                               ^         |       |         |
                               |   reject| breach|    error|/0 rows
                               |         v       v         v
                               +------ repair <--+--- probe_values
                                      (max 2 attempts)
```

`guard` asks "is this safe?"; `policy` asks "is this correct for our data?"
— two different questions, two different mechanisms (see Security below).
Fixed stages keep the system debuggable and securable; the agentic decision
points live *inside* the stages (is the schema sufficient, is a failure
repairable, is a chart warranted), not in which stage runs next.

**Tool surface is intentionally small.** Only things the model cannot do by
thinking are tools: `list_tables`, `get_schema`, `search_column_values`,
`run_sql`. SQL generation and result explanation are graph nodes /
structured LLM output, not tools — wrapping them as tools would just be the
model calling a function whose body is another call to the model.
`search_column_values` exists specifically to catch literal mismatches
("engineering" vs the stored `Engineering`) before they become silent wrong
answers.

**Security is three independent layers that fail differently** (not three
copies of the same check):
1. DB role `sql_agent` — `SELECT`-only on schema `hr`, never used for
   migrations (that's `hr_owner`).
2. `sqlagent/db/guard.py` — parses generated SQL with `sqlglot`, walks the
   full AST (not just the root node — data-modifying CTEs hide inside),
   rejects anything off an allowlist of tables/statement shapes, and
   **executes the SQL regenerated from the inspected tree**, never the
   model's original string (closes parser-differential attacks).
3. Read-only transaction + statement timeout + row/byte caps at execution.

**Correctness has its own layer, separate from safety.**
`sqlagent/db/policy.py` checks business invariants on the AST (active-status
filter, `end_date IS NULL` effective-dating, cents→dollars scaling,
`COUNT(DISTINCT ...)` for join fan-out) and feeds the model the exact
missing clause on repair. This exists because a 3B local model could not
reliably hold ~8 prose rules in a system prompt — more/better wording made
scores *worse*, not better. The rule of thumb that came out of this: **any
invariant you can check mechanically must not depend on an LLM's attention
span.**

**The HR schema has deliberate traps** (`backend/db/001_schema.sql`):
salaries are in `amount_cents`; only the `salaries` row with
`end_date IS NULL` is current; `employees.status` is `A`/`T`/`L` (soft
delete — filter to `A` for "current" employees); `departments.name` is
title-cased (`Engineering`, not `engineering`); joining `project_members`
fans out one row per member. These are why naive single-shot SQL
(`--baseline`) gets most questions silently wrong — see
`backend/evals/BASELINE.md`.

**Schema context is assembled, not dumped.** A compact catalog (table names
+ one-line purpose) stays in context always; the agent requests DDL for 2-5
candidate tables; the hand-written semantic layer
(`backend/sqlagent/semantics/model.yaml`) for those tables is merged in.
**Tune `model.yaml` first** when an answer is wrong for data-semantics
reasons rather than SQL-syntax reasons.

**LLM provider abstraction is mandatory, not optional**
(`backend/sqlagent/llm.py`'s `LLMClient` protocol): Gemini (free tier,
primary) and Ollama `qwen2.5-coder:3b` (offline fallback, no paid keys
available) are swappable via `LLM_PROVIDER` env var / `--provider` flag with
no code changes.

**Conversation memory** (`--chat`, and the web UI's per-session history) only
carries forward the prior turn's SQL/answer — not raw chat text — and only
after a *successful* turn (a `give_up` has nothing trustworthy to hand the
next question). It resolves elliptical follow-ups ("what about just
engineering?") but not a grammatically complete new question that a human
would read as continuing the same theme — that's a known limit, not a bug.

**SSE streaming** (`backend/api/`) reads the LangGraph `astream(...,
stream_mode=["updates", "values"])` tuple stream directly — `"updates"` per
node maps 1:1 onto the existing CLI trace lines, `"values"` gives the final
merged state with no second `ainvoke()` needed. The frontend
(`frontend/src/api.js`) reads the streamed POST response by hand
(`fetch` + `response.body.getReader()`) because native `EventSource` can't
send a POST body. CORS (`FRONTEND_ORIGINS` env var, `api/main.py`'s
`CORSMiddleware`) is deliberate even in dev, since any real deployment needs
it anyway.

## Where things live

| Path | What |
| --- | --- |
| `backend/ask.py` | CLI entrypoint |
| `backend/api/` | FastAPI app — routes, sessions, SSE/JSON serialization |
| `backend/sqlagent/agent/graph.py` | LangGraph wiring (nodes + edges) |
| `backend/sqlagent/agent/nodes.py` | Each step, and the routing/classification decisions |
| `backend/sqlagent/db/guard.py` | Security: is this SQL safe? |
| `backend/sqlagent/db/policy.py` | Correctness: is this SQL right for our data? |
| `backend/sqlagent/semantics/model.yaml` | Business rules — tune this first when answers are wrong |
| `backend/sqlagent/baseline.py` | Phase 1: single-shot NL→SQL, no agent, for comparison |
| `backend/db/` | Schema DDL, role grants, seed data, `rebuild.sh` |
| `backend/evals/` | Golden questions (`questions.yaml`), scoring harness (`run.py`), recorded results |
| `frontend/src/App.jsx` | Chat UI — session id, turn list, input |
| `frontend/src/api.js` | Hand-rolled SSE stream reader |

## Notes for future changes

- Python 3.12+ via `uv` only — system Python here is too old (no `X | None`,
  no `match`). `pyproject.toml`'s `pythonpath`/`[tool.pyright] extraPaths`
  both need the same entry if you ever reintroduce a `src/` layout.
- No linter is configured — don't assume `ruff`/`black` are wired in.
- Scoring in `evals/run.py` is by result-set equivalence (same rows,
  order-insensitive), not string match — a different query returning the
  same rows is correct.
- When adding a guard or policy rule, add it to the AST check
  (`guard.py`/`policy.py`) plus a `MUST_REJECT`/violation test — don't rely
  on prompt wording for anything mechanically verifiable.
