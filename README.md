# SQL Agent

Ask questions in plain English, get answers from a PostgreSQL database.

```bash
uv run ask.py "how many people work in Sales?"
```

```
Agent trace
  retrieve_schema  6 tables, 3746 chars incl. semantic layer
  draft_sql        SELECT COUNT(DISTINCT e.id) ...
  guard            passed — tables: departments, employees
  policy           invariants satisfied
  execute          1 rows
  explain          12 people work in Sales.

Answer  12 people work in Sales.

SQL
  SELECT COUNT(DISTINCT e.id) AS number_of_people
  FROM hr.employees e JOIN hr.departments d ON e.dept_id = d.id
  WHERE e.status = 'A' AND d.name = 'Sales'

Rows   1  (repairs: 0)

number_of_people
----------------
12
```

## Before you start

Two services must be up:

```bash
pg_isready                      # Postgres — should say "accepting connections"
pgrep -f "ollama serve" || ollama serve &     # Ollama, for the local model
```

If the database is missing or you want a clean slate:

```bash
./db/rebuild.sh                 # drops and rebuilds hrdb, idempotent
```

## Asking questions

```bash
uv run ask.py "what is the total payroll cost?"
uv run ask.py "which department has the highest average salary?"
uv run ask.py "who are the top 5 earners in Engineering?"
uv run ask.py "how many engineers are on active projects?"
```

| Flag | Effect |
| --- | --- |
| *(none)* | The Phase 2 agent — schema + semantic layer + guard + policy + repair loop |
| `--baseline` | The Phase 1 naive pipeline: one LLM call, no agent. For comparison |
| `--provider gemini` | Use Gemini instead of the local model (needs a key in `.env`) |
| `--chat` | Interactive multi-turn session with conversation memory (not available with `--baseline`) |

## Chat mode

Every single-shot question above starts from nothing — no memory of anything
asked before. `--chat` keeps a short history of the last few turns in memory
for one terminal session, so a follow-up question can refer back:

```
$ uv run ask.py --chat
> how many employees are active?
Answer  53 employees are currently active.

> what about just engineering?
Answer  22 active employees work in Engineering.
```

The second question never says "active" or "employees" — the agent resolves
it from the first turn's SQL and answer. Type `exit` (or Ctrl-D) to end the
session. Only successful turns are remembered; a question that ends in
`give_up` has nothing trustworthy to hand the next one.

## Reading the output

The **agent trace** is the interesting part — it shows each step as it happened:

| Trace line | Meaning |
| --- | --- |
| `retrieve_schema` | Pulled table definitions, sample values and business rules |
| `draft_sql` | The model's first attempt |
| `guard` | Security check. `REJECTED` means it tried something unsafe |
| `policy` | Correctness check. `VIOLATION` means valid SQL that would give wrong numbers |
| `repair #1` | It was told exactly what was wrong and tried again |
| `probe` | Got zero rows, went looking for a near-miss value (`engineering` vs `Engineering`) |
| `execute` | Ran it |
| `explain` | Asked the same model for a one-sentence plain-English summary of the rows |

`(repairs: 1)` at the bottom tells you it did not get there first try.

## Checking an answer is right

The agent prints the SQL it ran. Paste it into `psql` and compare:

```bash
psql -d hrdb -c "SELECT COUNT(*) FROM hr.employees e
                 JOIN hr.departments d ON d.id = e.dept_id
                 WHERE d.name = 'Sales' AND e.status = 'A';"
```

Or browse the data directly:

```bash
psql -d hrdb                    # then \dt hr.*  to list tables
psql -d hrdb -c "\d hr.salaries"
```

**Worth knowing:** this database has deliberate traps. Salaries are in *cents*,
only the row with `end_date IS NULL` is current, and `status` is `A`/`T`/`L`.
A wrong answer here usually looks completely plausible. Compare the two:

```bash
uv run ask.py "what is the total payroll cost?" --baseline   # 7,694,000  WRONG
uv run ask.py "what is the total payroll cost?"              # 6,762,000  right
```

The baseline is off by $932,000 and nothing in its output says so.

## Scoring

```bash
uv run python evals/run.py agent      ollama    # 6/6
uv run python evals/run.py baseline   ollama    # 1/6
```

Scored by **result-set equivalence** — a different query returning the same rows
counts as correct.

### Adding your own test question

Edit `evals/questions.yaml`:

```yaml
- id: my_question
  question: "How many people joined this year?"
  traps: [status]
  expected_sql: |
    SELECT COUNT(*) FROM hr.employees
    WHERE status = 'A' AND hired_on >= date_trunc('year', CURRENT_DATE)
```

Write `expected_sql` by hand and verify it in `psql` first — the harness compares
against whatever it returns, so a wrong expectation scores a right answer as
wrong. (One of mine was unanswerable: 43 people tied at 3 PTO days, so "top 10"
picked an arbitrary 10.)

## Tests

```bash
uv run pytest                   # 75 tests, no database or model needed
```

- `tests/test_guard.py` — 22 attacks that must be rejected. The threat model as code
- `tests/test_policy.py` — business invariants: status filter, effective dating, money scaling (only the final output is checked, not an internal subquery's)
- `tests/test_nodes.py` — explain_results degrades gracefully when the LLM call fails or returns nothing; draft_sql/repair forward conversation history to the client
- `tests/test_llm.py` — the explain() prompt samples and notes truncation correctly; history renders capped, and only appears in a prompt when given

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `ConnectionError: Failed to connect to Ollama` | `ollama serve &` |
| `connection to server ... failed` | `brew services start postgresql@17` |
| `model 'x' not found` | `ollama pull qwen2.5-coder:3b` |
| Answers look wrong | Run with `--baseline` to see if the agent is helping; check the trace |
| `0 rows` | Look for a `probe` line — usually a text literal that matched nothing |

## Where things live

| Path | What |
| --- | --- |
| `ask.py` | CLI |
| `src/sqlagent/agent/graph.py` | The LangGraph wiring |
| `src/sqlagent/agent/nodes.py` | Each step, and the routing decisions |
| `src/sqlagent/db/guard.py` | Security: is this SQL safe? |
| `src/sqlagent/db/policy.py` | Correctness: is this SQL right for our data? |
| `src/sqlagent/semantics/model.yaml` | The business rules — **tune this first** when answers are wrong |
| `db/` | Schema, roles, seed data |
| `evals/` | Golden questions, scoring, and the recorded results |

Design rationale: [ARCHITECTURE.md](ARCHITECTURE.md) ·
Results: [evals/BASELINE.md](evals/BASELINE.md), [evals/PHASE2.md](evals/PHASE2.md)
