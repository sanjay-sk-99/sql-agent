# Phase 2 — the agent, and what actually fixed each failure

**Run:** 2026-12-06 · `ollama` / `qwen2.5-coder:3b` · 6 golden questions

| | Score |
| --- | --- |
| Phase 1 baseline, same model | **1 / 6** |
| Phase 2 agent | **6 / 6** (stable across repeated runs) |

Three of the six need a repair pass to get there, so the loop is doing real work
rather than decorating a result the first draft already had.

## The graph

```
START -> retrieve_schema -> draft_sql -> guard -> policy -> execute -> END
                                ^          |        |          |
                                |    reject|  breach|     error|/0 rows
                                |          v        v          v
                                +------- repair <---+--- probe_values
                                        (max 2)
```

`guard` asks **is this safe?** · `policy` asks **is this correct for our data?**

## What fixed what

Honest attribution, because "we added an agent" explains nothing:

| Failure | What fixed it |
| --- | --- |
| Salaries in cents | Semantic layer |
| `'engineering'` vs `'Engineering'` | Sample values in schema context |
| Historical salary rows duplicating people | **Policy node** (the semantic layer alone was not enough) |
| Terminated employees counted | **Policy node** (same) |
| Hallucinated `p.status` column | Semantic layer, after it was told `ended_on IS NULL` means active |
| `SUM(hours)` for PTO, always zero | Semantic layer |
| Fan-out counted with `COUNT(*)` | Policy node |

## The thing worth taking away

The semantic layer alone got **4/6**. It stalled there, and more prompt tuning
made it worse, not better.

Several rounds of rewording the same rules produced this sequence:

| Semantic layer version | Score |
| --- | --- |
| Prose rules | 3/6 |
| Emphatic prose (`ALWAYS ... listing, counting, averaging, ranking`) | 4/6 |
| Three more rules added | 4/6, with a regression on a previously passing question |
| Compressed to one line per rule | 2/6 |
| Emphasis restored + system-prompt checklist | 3/6 |
| **Same prompt + policy node** | **6/6** |

A 3B model cannot reliably hold eight rules at once. Rewording them moves which
rule gets dropped; it does not stop one being dropped.

> **The fix was to stop asking.** `status = 'A'` and `end_date IS NULL` are
> invariants we can verify on the AST, so `db/policy.py` checks them in code and
> hands the model the exact missing clause. That is the same argument as the
> security guard, applied to correctness: **a rule you can check mechanically
> should never depend on an LLM's attention span.**

The repair loop only became useful once the feedback was specific. "That was
wrong" changes nothing; "add `AND e.status = 'A'` to the WHERE clause" is fixed
on the next pass, every time.

## Bugs found while building

- **The repair loop was theatre at first.** Temperature 0 made every retry
  byte-identical to the query that had just failed. Repairs now warm up
  (`0.2 * attempt`), and an unchanged query ends the loop instead of spending
  the remaining attempts re-running a known failure.
- **`COUNT(DISTINCT x)` was never detected.** sqlglot models it as
  `Count(this=Distinct(...))`, not `args["distinct"]` — which is always `None`.
  The fan-out check silently never fired. Caught by testing the checker rather
  than trusting the API.
- **The model emitted `SELECT money_usd`.** The semantic layer named a snippet
  `money_usd:` and the model used the key as a column name. Pattern keys are now
  phrased as sentences so they cannot be mistaken for identifiers.
- **One eval question was unanswerable.** "Top 10 by PTO days" with 43 people
  tied at 3 days picks an arbitrary 10. Fixed with an explicit tiebreak — a flaw
  in the test, not the agent.

## Reproducing

```bash
./db/rebuild.sh
uv run python evals/run.py baseline ollama   # 1/6
uv run python evals/run.py agent    ollama   # 6/6
uv run pytest                                 # 53 tests
```
