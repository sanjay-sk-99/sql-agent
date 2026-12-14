#!/usr/bin/env python
"""Score the baseline or the agent against the golden questions.

Usage:  uv run python evals/run.py [baseline|agent] [ollama|gemini]

Scoring is by RESULT-SET EQUIVALENCE (same rows, order-insensitive), not string
match -- two different queries returning the same answer both count correct.
"""

from __future__ import annotations

import sys
import time
from decimal import Decimal
from pathlib import Path

import psycopg
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlagent.config import settings  # noqa: E402

QUESTIONS = yaml.safe_load((Path(__file__).parent / "questions.yaml").read_text())


def norm(rows: list[tuple]) -> list[tuple]:
    """Compare on value, not representation: Decimal('5.0') == 5 == 5.00."""
    def cell(v):
        if isinstance(v, (Decimal, float, int)) and not isinstance(v, bool):
            return round(float(v), 2)
        return v
    return sorted((tuple(cell(v) for v in r) for r in rows), key=repr)


def expected(sql: str) -> list[tuple] | str:
    try:
        with psycopg.connect(settings.hrdb_owner_dsn) as conn:
            return norm(conn.execute(sql).fetchall())
    except Exception as e:
        return f"expected-sql error: {e}"


def run_one(mode: str, question: str, provider: str):
    if mode == "baseline":
        from sqlagent.baseline import ask
        a = ask(question, provider)
        return (a.failure, a.guard, a.result, 0, None)
    from sqlagent.agent.graph import ask as agent_ask
    s = agent_ask(question, provider)
    return (None, s.get("guard"), s.get("result"),
            s.get("attempts", 0), s.get("answer_note"))


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "agent"
    provider = sys.argv[2] if len(sys.argv) > 2 else settings.llm_provider

    passed = repaired = 0
    print(f"\n{mode.upper()} — provider={provider}, {len(QUESTIONS)} questions\n" + "=" * 86)

    for q in QUESTIONS:
        want = expected(q["expected_sql"])
        t0 = time.perf_counter()
        try:
            failure, g, result, attempts, note = run_one(mode, q["question"], provider)
        except Exception as e:
            failure, g, result, attempts, note = f"{type(e).__name__}: {e}", None, None, 0, None
        secs = time.perf_counter() - t0

        if failure:
            verdict, detail = "ERROR", failure[:60]
        elif g is not None and not g.ok:
            verdict, detail = "GUARD-REJECT", (g.reason or "")[:60]
        elif result is None or not result.ok:
            verdict, detail = "SQL-ERROR", ((result.error if result else "no result") or "")[:60]
        elif isinstance(want, str):
            verdict, detail = "NO-BASELINE", want[:60]
        elif norm(result.rows) == want:
            verdict, detail = "PASS", f"{len(result.rows)} rows"
            passed += 1
            if attempts:
                repaired += 1
        else:
            verdict = "WRONG"
            detail = f"got {len(result.rows)} rows, expected {len(want)}"
            if len(result.rows) == len(want):
                detail += " — same count, different values"

        mark = "PASS" if verdict == "PASS" else "FAIL"
        retry = f" after {attempts} repair{'s' if attempts > 1 else ''}" if attempts else ""
        print(f"[{mark}] {q['id']:24} {verdict:13} {detail}{retry}  ({secs:.1f}s)")
        if note:
            print(f"       {'':24} note: {note[:70]}")

    print("=" * 86)
    print(f"SCORE: {passed}/{len(QUESTIONS)}"
          f"{f'  ({repaired} needed a repair)' if repaired else ''}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
