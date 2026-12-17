"""Phase 1: the naive baseline. One LLM call, no agent, no loop, no repair.

This exists to FAIL in measurable ways. Phase 2 is measured against it.
Deliberately absent: the semantic layer, table selection, value lookup, retries.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlagent.db import executor, guard, introspect
from sqlagent.llm import SqlDraft, get_client


@dataclass
class Answer:
    question: str
    draft: SqlDraft | None = None
    guard: guard.GuardResult | None = None
    result: executor.QueryResult | None = None
    failure: str | None = None


def ask(question: str, provider: str | None = None) -> Answer:
    # Naive on purpose: every table's plain DDL, no semantics, no selection.
    schema = introspect.get_schema(sorted(guard.ALLOWED_TABLES), with_samples=False)

    client = get_client(provider)
    try:
        draft = client.draft_sql(question, schema)
    except Exception as e:
        return Answer(question, failure=f"LLM call failed: {type(e).__name__}: {e}")

    verdict = guard.check(draft.sql)
    if not verdict.ok:
        # Phase 1 stops here. Phase 2 will loop back and repair.
        return Answer(question, draft=draft, guard=verdict)

    return Answer(question, draft=draft, guard=verdict, result=executor.run(verdict))
