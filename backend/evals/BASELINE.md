# Phase 1 baseline — recorded failures

**Run:** 2026-12-06 · provider `ollama` / `qwen2.5:3b` · 6 golden questions
**Score: 0 / 6**

> Re-run later with `qwen2.5-coder:3b` for a like-for-like comparison against
> the Phase 2 agent: the baseline scores **1/6** with that model, the agent 6/6.
> See [PHASE2.md](PHASE2.md).

This is the measurement Phase 2 is judged against. Every failure below should
become a pass once the agent has a semantic layer, value lookup and a repair loop.

| Question | Verdict | What went wrong |
| --- | --- | --- |
| `top_paid_engineering` | WRONG | Same row count, different values |
| `headcount_by_dept` | WRONG | Same row count, different values |
| `avg_salary_by_dept` | WRONG | Same row count, different values |
| `total_payroll` | WRONG | Same row count, different values |
| `pto_days` | WRONG | 1 row returned, 10 expected |
| `engineers_on_projects` | SQL-ERROR | Hallucinated column `p.status` |

## The three failure classes

**1. Silently wrong (4 of 6) — the dangerous one.**
The query runs, the guard passes, rows come back, nothing errors. The numbers
are simply incorrect. Nothing in the system tells you.

**2. Wrong shape (1 of 6).**
Returned 1 row where 10 were expected — an aggregation the model got wrong.

**3. Hard error (1 of 6) — the easy one.**
```
UndefinedColumn: column p.status does not exist
HINT: Perhaps you meant to reference the column "e.status".
```
Postgres says exactly what is wrong *and* how to fix it. Phase 1 throws that
message away. Phase 2's repair loop feeds it back — this class should approach
zero with one retry.

## Worked example: the inconsistency

The same model, two runs, same schema:

```sql
-- Run A: "top 5 highest paid engineers"
... WHERE e.status = 'A' AND s.end_date IS NULL ...   -- got effective dating RIGHT
                                                      -- but no department filter at all

-- Run B: "top 5 highest paid people in Marketing"
... JOIN hr.salaries s ON e.id = s.employee_id ...    -- got department RIGHT
    WHERE e.status = 'A'                              -- but FORGOT end_date IS NULL
```

Run B's output:
```
Joan Clarke      138000
Leslie Lamport   137000
Ruth Teitelbaum  136000
Joan Clarke      130000   <- same person, historical salary
Leslie Lamport   129000   <- same person, historical salary
```

A "top 5" that is really 3 people, two of them counted twice.

**The finding:** without a semantic layer the model does not fail consistently —
it *guesses*, and the guesses vary between runs. You cannot fix guessing with a
better prompt. That is what the semantic layer is for.

## Reproducing

```bash
./db/rebuild.sh                           # rebuild hrdb from scratch
uv run python evals/baseline_run.py ollama
```

Scoring is by result-set equivalence (same rows, order-insensitive), not string
match — two different queries that return the same answer both count as correct.
