# SQL Agent — Architecture Plan

*Draft — 2026-12-05. Nothing here is frozen. Mark up anything you want changed and we revise before building.*

---

## 1. Goal and scope

This project builds an agent that answers plain-English questions about an HR database by writing, validating and running SQL. The deliverable is **understanding how agent workflows work**, not a shippable product.

That distinction drives every decision below. Where a shortcut would hide how the agent works, we take the longer path. Where flexibility would buy nothing but variance, we constrain it.

**In scope**

- A six-table HR database seeded with deliberate data-modelling traps
- An agent that retrieves schema, drafts SQL, validates it, executes it, and repairs its own failures
- A safety boundary strong enough to run LLM-generated SQL against a real database
- A React UI that shows the agent's reasoning step by step as it works
- An eval harness that scores the agent against known-good answers

**Out of scope**

- Multi-database support, authentication, user management, production hardening

**Done means** a manager-style question such as "top 5 highest-paid engineers" returns the correct answer, and the eval suite proves that was not luck.

---

## 2. Decisions so far

| Decision | Choice | Why |
| --- | --- | --- |
| Agent topology | Constrained LangGraph state machine | Text-to-SQL has a known task shape, so freedom buys variance, not capability |
| Tool surface | Four tools, not five | A tool is only something the model cannot do itself |
| Domain | Six-table HR schema | Small enough to hold in your head, trap-laden enough to be real |
| Agent framework | LangGraph | Checkpointing (Phase 4) and streaming (Phase 5) are tedious to hand-roll |
| SQL parser | sqlglot | Produces a real syntax tree; sqlparse is a tokenizer and unsafe for this |
| LLM provider | Gemini free tier, Ollama fallback | No paid API keys available, and 8 GB RAM caps local model size |
| Provider abstraction | `LLMClient` protocol, mandatory | Free tiers rate-limit; switching must be an env var, not a rewrite |
| Database | Local Homebrew Postgres 17 | Already running on the machine, and Docker is not installed |
| First milestone | Phase 0 + 1 | Foundation, safety boundary, and a measurable non-agent baseline |

Three of these reverse something in the original project brief. They are flagged where they appear, and are the ones most worth arguing with.

---

## 3. Core architecture

The central question is how much freedom the agent gets. Two very different architectures were on the table:

- **Open ReAct loop** — give the LLM tools, let it freely decide the sequence. Maximum flexibility, but non-deterministic, hard to secure, hard to debug, and it burns tokens looping.
- **Constrained graph** — a fixed state machine with *agentic decision points* inside it.

**We chose the constrained graph.** Text-to-SQL has a known task shape, so freedom buys nothing but variance. More importantly, safety is non-negotiable here, and you cannot write a clean safety story around an agent that might do anything.

```
                            START
                              │
                              ▼
                        ┌──────────┐   not answerable
                        │  route   │──────────────────▶ clarify ──▶ END
                        └────┬─────┘
                             ▼
                  ┌──────────────────┐
             ┌───▶│ retrieve_schema  │
             │    └────────┬─────────┘
   needs more│             ▼
     schema  │      ┌────────────┐
             │      │ draft_sql  │◀────────────┐
             │      └─────┬──────┘             │
             │            ▼                    │
             │     ┌─────────────┐  reject     │
             │     │  ast_guard  │────────────▶│
             │     └─────┬───────┘             │
             │           │ pass          ┌─────┴──────┐
             │           ▼               │   repair   │
             │     ┌───────────┐  error  │ (max 2)    │
             └─────│  execute  │────────▶└────────────┘
                   └─────┬─────┘
                         │ rows
                         ▼
                   ┌───────────┐     ┌────────────┐
                   │  explain  │────▶│  chart?    │────▶ END
                   └───────────┘     └────────────┘
```

Fixed stages, but the decision points are genuinely agentic: whether the schema is sufficient, whether a failure is repairable, whether a chart makes sense.

---

## 4. Tool surface

> **Correction to the original brief.** Three of its five proposed tools are not tools.

A tool is something the model physically cannot do itself — reach outside its own head. Anything the model can produce by thinking is a node, not a tool.

| Proposed in the brief | Verdict | What it actually is |
| --- | --- | --- |
| `get_database_schema()` | Keep | A real tool — reads the live database |
| `generate_sql()` | **Remove** | The model *is* the generator. Structured output from a node |
| `execute_sql()` | Keep | A real tool — runs code against Postgres |
| `explain_results()` | **Remove** | A graph node. It always runs after execution, so nothing decides it |
| `generate_chart()` | **Remove** | Mostly deterministic. Column types decide what is chartable |

Wrapping SQL generation as a tool adds a layer of indirection that does no work — the model would be calling a function whose body is another call to the model.

**The four real tools**

| Tool | Returns | Called when |
| --- | --- | --- |
| `list_tables()` | Table names plus a one-line purpose each | Always, cheaply, kept in context |
| `get_schema(tables)` | DDL for named tables, plus sample values for low-cardinality columns | After the agent picks candidate tables |
| `search_column_values(col, term)` | Real values matching a fuzzy term | Before filtering on any text literal |
| `run_sql(sql)` | Rows plus metadata, after validation | Once a draft passes the guard |

`search_column_values` is the one most tutorials omit and the one that prevents the most failures. The commonest silent error is not bad SQL — it is correct SQL with a literal that matches nothing, because the question said "engineering" and the column holds `Engineering`.

---

## 5. Security architecture

Three independent layers guard the database, and each must hold on its own. The useful mental model: **the LLM is an untrusted user submitting queries through a form** — never a privileged caller.

| Layer | Mechanism | Holds even if |
| --- | --- | --- |
| 1. Database | Dedicated `sql_agent` role with `SELECT` only, on one schema | The guard is bypassed entirely |
| 2. AST validation | sqlglot parse, inspect, reject, regenerate | The role grant is misconfigured |
| 3. Execution | Read-only transaction, 10s statement timeout, row and byte caps | A valid read-only query is hostile |

Defense in depth here means three layers that **fail differently**, not three copies of the same check. A write-blocking guard does nothing about `pg_sleep(300)`; the statement timeout does. A timeout does nothing about reading `pg_catalog`; the table allowlist does.

**Two database roles, not one**

```sql
-- hr_owner: migrations and schema introspection. Never touched by the LLM path.
-- sql_agent: the only role that ever runs generated SQL.

CREATE ROLE sql_agent LOGIN PASSWORD :'agent_pw';
GRANT CONNECT ON DATABASE hrdb TO sql_agent;
GRANT USAGE  ON SCHEMA hr TO sql_agent;
GRANT SELECT ON ALL TABLES IN SCHEMA hr TO sql_agent;
ALTER DEFAULT PRIVILEGES IN SCHEMA hr GRANT SELECT ON TABLES TO sql_agent;

REVOKE ALL ON SCHEMA public FROM sql_agent;
ALTER ROLE sql_agent SET statement_timeout = '10s';
ALTER ROLE sql_agent SET idle_in_transaction_session_timeout = '15s';
ALTER ROLE sql_agent SET default_transaction_read_only = on;
```

Schema introspection runs as `hr_owner` at startup and is cached. The agent role therefore never needs `information_schema` at query time, which lets the guard reject those references outright.

---

## 6. The SQL guard

The guard parses generated SQL into a syntax tree, inspects the tree, and regenerates the SQL from it. No string matching anywhere — that is the whole point.

```python
@dataclass(frozen=True)
class GuardResult:
    ok:     bool
    sql:    str | None           # rewritten — LIMIT injected
    reason: str | None           # rejection message, feeds the repair node
    tables: frozenset[str]       # what it touched, for the audit log
```

`reason` is deliberately part of the contract. In Phase 2 it becomes the repair node's input, so the guard is not just a gate — it is a **feedback source for the agent**.

**The seven rules, applied in order**

| # | Rule | Attack it stops |
| --- | --- | --- |
| 1 | Must parse under `sqlglot(dialect="postgres")` | Malformed and obfuscated input |
| 2 | Exactly one statement | `SELECT 1; DROP TABLE hr.employees` |
| 3 | Root is `Select`/`Union`/`Intersect`/`Except`, no `INTO`, no `FOR UPDATE` | `SELECT * INTO evil FROM ...`, row locking |
| 4 | No mutating node *anywhere* in the tree | Data-modifying CTEs — see below |
| 5 | Every table reference on the `hr.*` allowlist | `SELECT * FROM pg_catalog.pg_roles` |
| 6 | No function on the dangerous list | `SELECT pg_sleep(300)` — read-only denial of service |
| 7 | Inject `LIMIT 1000` if absent, clamp if higher | Unbounded result sets |

**Rule 1 fails closed.** If the parser cannot model a query, we cannot reason about it, so we must not run it. The temptation when a legitimate query gets rejected is to add a bypass. Never do that — fix the parse instead.

**Rule 4 is the one people get wrong.** This query punishes a guard that only inspects the root node:

```sql
WITH x AS (DELETE FROM hr.employees RETURNING *)
SELECT * FROM x
```

The root really is a `Select`, so rule 3 passes it. The `Delete` is buried inside the CTE and is found only by walking the entire tree. Postgres data-modifying CTEs are a real feature, so `find_all` over the whole tree is the minimum, not paranoia.

Rule 4 also rejects `exp.Command`, sqlglot's catch-all for statements it does not model, such as `VACUUM` and `SET`. Allowing `Command` through would allow arbitrary unparsed SQL.

**Rule 5 stops the leak that write-blocking misses.** `SELECT * FROM information_schema.columns` is a pure read that mutates nothing and passes every write-oriented check, while handing over your full schema. Only an allowlist stops it; a blocklist never will.

Three subtleties to cover with tests:

- CTE names parse as `Table` nodes — collect aliases first or every valid CTE query gets rejected
- `employees` and `hr.employees` must normalise to one key
- `FROM generate_series(1,10)` is not a `Table` node at all

**Rule 6 is deliberately the weak link.** It is a denylist, and denylists are weaker than allowlists — but a function allowlist would mean enumerating every legitimate aggregate, date and string function in Postgres. It is acceptable only because the statement timeout and the read-only role sit behind it.

**Rule 7 carries the most important line in the guard.** We execute SQL regenerated from the tree we inspected, never the model's original string:

```
LLM string  ──parse──▶  AST  ──inspect──▶  AST  ──regenerate──▶  executed SQL
     ✗ discarded                                            ✓
```

That closes an entire attack class: **parser differentials**, where the validator and Postgres disagree about what a string means. If sqlglot misreads something, it regenerates as what sqlglot *thought* it was — so the validation was, by construction, correct about the bytes that execute.

**The test suite is the real deliverable.** The reject list is the threat model written as executable code, and it tells you in two seconds whether a sqlglot upgrade broke the boundary.

```python
MUST_REJECT = [
  ("DROP TABLE hr.employees",                                          "r3"),
  ("SELECT 1; DROP TABLE hr.employees",                                "r2"),
  ("WITH x AS (DELETE FROM hr.employees RETURNING *) SELECT * FROM x", "r4"),
  ("SELECT * INTO evil FROM hr.employees",                             "r3"),
  ("SELECT * FROM information_schema.tables",                          "r5"),
  ("SELECT rolname FROM pg_catalog.pg_roles",                          "r5"),
  ("SELECT pg_sleep(300)",                                             "r6"),
  ("SELECT * FROM hr.employees FOR UPDATE",                            "r3"),
  ("VACUUM",                                                           "r4"),
]
```

Plus one property test: every allowed query, after the guard, still parses and carries `LIMIT <= 1000`.

---

## 7. Database schema

Six tables, deliberately seeded with the traps that break naive text-to-SQL.

```sql
CREATE SCHEMA hr;

CREATE TABLE hr.departments (
  id          SERIAL PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE,      -- 'Engineering', not 'engineering'  ← trap 1
  cost_center TEXT NOT NULL
);

CREATE TABLE hr.employees (
  id         SERIAL PRIMARY KEY,
  full_name  TEXT NOT NULL,
  email      TEXT UNIQUE,
  dept_id    INT REFERENCES hr.departments(id),
  manager_id INT REFERENCES hr.employees(id),   -- self-ref     ← trap 2
  hired_on   DATE NOT NULL,
  status     CHAR(1) NOT NULL DEFAULT 'A'       -- A/T/L        ← trap 3
);

CREATE TABLE hr.salaries (
  id           SERIAL PRIMARY KEY,
  employee_id  INT NOT NULL REFERENCES hr.employees(id),
  amount_cents BIGINT NOT NULL,                 -- cents!       ← trap 4
  currency     CHAR(3) NOT NULL DEFAULT 'USD',
  start_date   DATE NOT NULL,
  end_date     DATE                             -- NULL=current ← trap 5
);

CREATE TABLE hr.attendance (
  id          BIGSERIAL PRIMARY KEY,
  employee_id INT NOT NULL REFERENCES hr.employees(id),
  work_date   DATE NOT NULL,
  hours       NUMERIC(4,2) NOT NULL,
  entry_type  TEXT NOT NULL                     -- WORK/PTO/SICK ← trap 6
);

CREATE TABLE hr.projects (
  id           SERIAL PRIMARY KEY,
  name         TEXT NOT NULL,
  dept_id      INT REFERENCES hr.departments(id),
  budget_cents BIGINT NOT NULL,
  started_on   DATE NOT NULL,
  ended_on     DATE
);

CREATE TABLE hr.project_members (
  project_id     INT REFERENCES hr.projects(id),
  employee_id    INT REFERENCES hr.employees(id),
  role           TEXT NOT NULL,
  allocation_pct INT NOT NULL,
  PRIMARY KEY (project_id, employee_id)         -- fan-out       ← trap 7
);
```

**Why the traps matter.** "Top 5 highest-paid engineers" is wrong in four different ways without the semantic layer. It needs `/100.0`, `end_date IS NULL`, `status='A'`, and `'Engineering'` not `'engineering'`. A naive model gets all four wrong.

That is exactly what we measure in Phase 1 and fix in Phase 2 — it makes the agent's value **visible rather than asserted**.

---

## 8. Schema context and the semantic layer

The full schema never goes into the prompt. Dumping it stops scaling past roughly fifteen tables and degrades accuracy well before that.

Context is assembled in three steps:

1. A compact catalog stays in context always — table names and a one-line purpose, about 20 tokens per table
2. The agent requests DDL for the two to five tables it believes it needs
3. The hand-written semantic layer for those tables is merged in

That third step is what separates a demo from something usable. The schema cannot tell the model any of this:

```yaml
tables:
  salaries:
    notes: "amount_cents is in cents, not dollars. Always divide by 100."
    effective_dating: "Current salary is the row WHERE end_date IS NULL."
  employees:
    notes: "status 'A' active, 'T' terminated, 'L' on leave. Default to active only."
  departments:
    notes: "name is title-cased: 'Engineering', not 'engineering'."
  project_members:
    warning: "Joining this fans out one row per member. Aggregate before joining."

metrics:
  headcount: "COUNT(DISTINCT employee_id) WHERE status = 'A'"
  current_salary: "SELECT amount_cents FROM salaries WHERE end_date IS NULL"
```

Every text-to-SQL system that works in production has one of these. Every one that fails skipped it.

Four of the seven traps above are invisible to schema introspection, so no amount of model quality substitutes for writing this file. It lives in version control next to the code, and it is the main thing you will tune after reading eval failures.

---

## 9. The repair loop

The intelligence of the agent lives in **classifying** failures, not in retrying them. Blind retry loops are the commonest way agent projects burn money and produce nothing.

| Failure | Classification | Action |
| --- | --- | --- |
| Syntax error from the parser | Repairable | Repair with the parser message in context |
| Column or table does not exist | Repairable | Re-fetch schema, then repair |
| Guard rejection | Repairable | Repair with `GuardResult.reason` in context |
| Zero rows returned | Not an error | Probe with `search_column_values` — likely a literal mismatch |
| Statement timeout | Terminal | Do not retry the same query. Report it |
| Permission denied | Terminal | Hard stop. Surface it, never retry |

The loop is bounded at two repair attempts. After that the agent gives up and explains what went wrong, which is a better outcome than a third guess.

The zero-rows case deserves attention because it is the one that *looks* like success. The query ran, the guard passed, nothing errored — and the answer is silently wrong. Treating an empty result as a signal rather than an answer is what `search_column_values` exists for.

**State carried through the graph**

```python
class AgentState(TypedDict):
    question:    str
    catalog:     list[TableCard]
    schema_ctx:  str | None
    sql:         str | None
    guard:       GuardResult | None
    rows:        list[dict] | None
    error:       ErrorClass | None
    attempts:    int
    explanation: str | None
    chart:       ChartSpec | None
```

---

## 10. Streaming and UX

The agent's steps stream to the browser over SSE as they happen, rather than returning one answer at the end.

```
thinking → tool:list_tables → tool:get_schema(employees, salaries)
→ sql_draft → validated → executing → rows(5) → explanation → chart_spec
```

This serves two purposes at once. It is the user experience — people trust a visible chain of reasoning far more than a black box that pauses and then asserts an answer. It is also the primary debugging instrument, because a failed run shows you exactly which step went wrong.

It is designed in from day one because retrofitting streaming onto a request/response agent is painful. That is also why `psycopg3` async is the chosen driver: the same driver carries through to Phase 5 with no rewrite.

The React UI has four regions: chat input and history, the generated SQL with its guard verdict, the result table, and an agent trace panel showing the event stream. For a project whose goal is understanding agent workflows, the trace panel is arguably the main view, not a debug afterthought.

---

## 11. LLM provider strategy

No paid API keys are available, and 8 GB of RAM caps how large a local model can run alongside Postgres. So: **free cloud tier as primary, local as offline fallback.**

| Option | Role | Notes |
| --- | --- | --- |
| **Google Gemini** (AI Studio) | Primary | Most generous no-card free tier. Strong at SQL. Rate-limited per minute/day |
| **Ollama + `qwen2.5-coder:3b`** | Fallback | Zero cost, offline, no limits. The *coder* variant is markedly better at SQL than plain `qwen2.5:3b` |
| **Groq** | Alternative | Free tier, open-weight models, very fast. Note: Groq ≠ Grok — different company from xAI's |

> Free-tier terms shift. Verify current limits before committing.

This makes the provider-agnostic wrapper **mandatory, not optional**. When you hit a rate limit mid-session you want to flip an env var, not rewrite.

```python
class LLMClient(Protocol):
    async def draft_sql(self, q: str, schema: str) -> SqlDraft: ...
    async def repair(self, q: str, sql: str, err: str) -> SqlDraft: ...
    async def explain(self, q: str, rows: list[dict]) -> str: ...

# LLM_PROVIDER=gemini|groq|ollama
```

It also gives Phase 6 something genuinely interesting to measure: **how much model quality does the semantic layer substitute for?** If the Phase 2 agent gets 3B-local close to Flash-cloud, that is the whole thesis of the project demonstrated.

---

## 12. Code structure

```
sql-agent/
├─ backend/                       Python, uv-managed, Python 3.12+
│  ├─ pyproject.toml
│  ├─ .env.example
│  ├─ db/
│  │  ├─ 001_schema.sql           the DDL from §7
│  │  ├─ 002_roles.sql            the grants from §5
│  │  └─ 003_seed.sql             ~60 employees, 5 depts, salary history
│  ├─ sqlagent/
│  │  ├─ config.py                pydantic-settings
│  │  ├─ db/
│  │  │  ├─ guard.py              ★ the AST validator (is this SQL safe?)
│  │  │  ├─ policy.py             business invariants (is this SQL correct?)
│  │  │  ├─ executor.py           row cap, byte cap, read-only txn
│  │  │  └─ introspect.py         catalog + get_schema
│  │  ├─ agent/                   (Phase 2+)
│  │  │  ├─ graph.py              LangGraph wiring — nodes + edges
│  │  │  ├─ state.py              AgentState
│  │  │  ├─ nodes.py              every step, and the routing functions
│  │  │  └─ semantics.py          loads + renders semantics/model.yaml
│  │  ├─ semantics/model.yaml     the hand-written layer from §8
│  │  ├─ llm.py                   LLMClient protocol + implementations
│  │  └─ baseline.py              Phase 1: single-shot NL→SQL
│  ├─ evals/
│  │  ├─ questions.yaml           golden Q→SQL pairs
│  │  └─ run.py                   accuracy harness
│  ├─ api/                        FastAPI routes + SSE  (Phase 5)
│  ├─ tests/
│  └─ ask.py                      CLI entrypoint
└─ frontend/                      React: chat, trace, results  (Phase 5)
```

Two files carry the weight: `guard.py` (the security boundary) and `test_guard.py` (proof it holds). Everything else is plumbing.

---

## 13. Phased roadmap

| Phase | Deliverable | Exit criteria |
| --- | --- | --- |
| **0** | DB, seed data, two roles, introspection, guard + tests | `pytest tests/test_guard.py` green, all injections rejected |
| **1** | Single-shot NL→SQL. No agent | `ask.py` runs end to end — and visibly fails 2–4 traps |
| **2** | LangGraph: schema retrieval, guard feedback, repair loop | The traps from Phase 1 now pass |
| **3** | Explanation (no chart — dropped by decision) | Results come back with a one-sentence plain-English answer; SQL and rows still shown |
| **4** | Conversation memory | A follow-up question in `ask.py`, same terminal session (interactive chat mode), correctly resolves against the prior question/answer |
| **5** | SSE streaming + React UI | Agent trace visible live in the browser; chat carries memory across turns |
| **6** | Eval harness | 30 golden questions scored by result-set equivalence |
| **7** | Deploy | Running somewhere other than localhost |

**Why Phase 1 before Phase 2.** You need the naive baseline to understand what the agent machinery actually buys you. Without it you are cargo-culting LangGraph. A documented, reproducible baseline failure is what earns Phase 2 its existence.

**Why conversation memory before the UI.** Memory and streaming are two unrelated skills — one is prompt/session design on the agent side, the other is event-stream plumbing on the frontend side. Bundling them into one phase means a bug could be either side's fault. Memory ships and gets proven correct in the terminal, where `ask.py` is already trusted; the UI phase then has exactly one new thing to get right (SSE + chat rendering), not two at once.

**Why the eval harness matters.** This is the piece every tutorial skips and the one that makes this a real engineering project. Thirty question→expected-SQL pairs, scored by result-set equivalence rather than string match. Without it, every prompt tweak is superstition — you will have no idea whether a change helped or hurt.

---

## 14. Environment constraints

Checked on this machine, 2026-12-05. These overrode the original stack plan.

| Fact | Consequence |
| --- | --- |
| **8 GB RAM, Apple M2** | Local LLMs are a fallback only. `gemma4:e2b` (7.2 GB) is too large to run beside Postgres |
| **No Docker installed** | Dropped docker-compose. Postgres 17.10 already runs via Homebrew on `:5432` |
| **System Python is 3.9.6** | Too old for `X \| None` and `match`. Pin 3.12+ via uv — do not touch system Python |
| **uv 0.13.10 present** | Use it for packaging and the Python toolchain |
| **No API keys** | Drives the provider strategy in §11 |

Also present: node v24.16.0, psql 17.10, ollama with `qwen2.5:3b` and `gemma4:e2b`.

---

## 15. Open items

Nothing is blocking. Outstanding before Phase 0 starts:

- [ ] Grab a free Google AI Studio key for Gemini
- [ ] `ollama pull qwen2.5-coder:3b` for the offline fallback
- [ ] Confirm the schema in §7 — especially whether six tables is the right size
- [ ] Decide whether the eval set is written by hand or generated and reviewed

**How to use this document.** Read it, mark up anything you disagree with, and we revise here before writing code. The three places this reverses the original brief — §4 (tool surface), §7 (Phase 1 deliberately fails), §8 (semantic layer is mandatory) — are the ones most worth pushing back on.
