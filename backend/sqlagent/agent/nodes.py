"""The graph's nodes. Each takes state, does one job, returns only what changed.

No node calls another. Routing is decided by the edge functions at the bottom,
which read state and return the name of the next node -- plain Python, no LLM.
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp

from sqlagent.agent.semantics import as_prompt
from sqlagent.agent.state import (
    MAX_ATTEMPTS, REPAIRABLE, TERMINAL, AgentState, ErrorClass,
)
from sqlagent.db import executor, guard, introspect, policy
from sqlagent.llm import LLMClient

# Maps the exception class name psycopg reports to what we should do about it.
_ERROR_MAP = {
    "UndefinedColumn": ErrorClass.UNDEFINED_COLUMN,
    "UndefinedTable": ErrorClass.UNDEFINED_TABLE,
    "UndefinedFunction": ErrorClass.SYNTAX,
    "SyntaxError": ErrorClass.SYNTAX,
    "GroupingError": ErrorClass.SYNTAX,
    "DatatypeMismatch": ErrorClass.SYNTAX,
    "QueryCanceled": ErrorClass.TIMEOUT,
    "InsufficientPrivilege": ErrorClass.PERMISSION,
    "InvalidTextRepresentation": ErrorClass.SYNTAX,
}


def _normalise(sql: str) -> str:
    """Whitespace- and case-insensitive comparison, for no-progress detection."""
    return " ".join((sql or "").lower().split())


def classify(error: str) -> ErrorClass:
    head = error.split(":", 1)[0].strip()
    return _ERROR_MAP.get(head, ErrorClass.OTHER)


# ------------------------------------------------------------------- nodes

def retrieve_schema(state: AgentState) -> dict:
    """Assemble what the model needs: DDL + real values + business rules.

    With six tables we fetch them all. Past ~15 tables this becomes a model-
    driven selection step; the shape of the node does not change.
    """
    tables = sorted(guard.ALLOWED_TABLES)
    ddl = introspect.get_schema(tables, with_samples=True)
    rules = as_prompt(tables)
    ctx = f"{ddl}\n\n{rules}"
    return {
        "schema_ctx": ctx,
        "trace": [{"step": "retrieve_schema",
                   "detail": f"{len(tables)} tables, {len(ctx)} chars incl. semantic layer"}],
    }


def draft_sql(state: AgentState, client: LLMClient) -> dict:
    draft = client.draft_sql(state["question"], state["schema_ctx"] or "",
                              state.get("history") or "")
    return {
        "sql": draft.sql,
        "reasoning": draft.reasoning,
        "guard": None, "result": None, "error": None, "error_detail": None,
        "trace": [{"step": "draft_sql", "detail": draft.sql}],
    }


def check_guard(state: AgentState) -> dict:
    verdict = guard.check(state["sql"] or "")
    if verdict.ok:
        return {"guard": verdict,
                "trace": [{"step": "guard", "detail": f"passed — tables: "
                                                      f"{', '.join(sorted(verdict.tables))}"}]}
    return {
        "guard": verdict,
        "error": ErrorClass.GUARD_REJECT,
        "error_detail": verdict.reason,
        "trace": [{"step": "guard", "detail": f"REJECTED — {verdict.reason}"}],
    }


def check_policy(state: AgentState) -> dict:
    """Business invariants, enforced on the AST rather than hoped for in a prompt.

    A violation here is not a crash -- the query would run and return plausible,
    wrong numbers. This node turns a silent error into a loud, repairable one.
    """
    verdict = policy.check(state["guard"].sql or "")
    if verdict.ok:
        return {"trace": [{"step": "policy", "detail": "invariants satisfied"}]}
    return {
        "error": ErrorClass.POLICY_VIOLATION,
        "error_detail": verdict.message,
        "trace": [{"step": "policy",
                   "detail": f"VIOLATION ({len(verdict.violations)}) — {verdict.message[:110]}"}],
    }


def execute(state: AgentState) -> dict:
    result = executor.run(state["guard"])
    if not result.ok:
        cls = classify(result.error or "")
        return {
            "result": result, "error": cls, "error_detail": result.error,
            "trace": [{"step": "execute", "detail": f"{cls.value} — {result.error}"}],
        }
    if not result.rows:
        # Zero rows is not an error -- and that is exactly why it is dangerous.
        return {
            "result": result, "error": ErrorClass.ZERO_ROWS,
            "error_detail": "query ran successfully but returned no rows",
            "trace": [{"step": "execute", "detail": "0 rows — probing for a literal mismatch"}],
        }
    # A policy violation that survived every repair still gets run (see
    # route_after_policy) -- clear it here so a good result isn't misread by
    # route_after_execute as a failure that needs to give up.
    return {"result": result, "error": None, "error_detail": None,
            "trace": [{"step": "execute", "detail": f"{len(result.rows)} rows"}]}


def probe_values(state: AgentState) -> dict:
    """Zero rows usually means a literal matched nothing. Go look up real values."""
    try:
        tree = sqlglot.parse_one(state["guard"].sql, dialect="postgres")
    except Exception:
        return {"hints": None, "trace": [{"step": "probe", "detail": "could not parse for probing"}]}

    literals = {
        lit.this for lit in tree.find_all(exp.Literal)
        if lit.is_string and len(str(lit.this)) > 1
    }
    findings: list[str] = []
    for table, column in introspect.text_columns():
        for term in literals:
            matches = introspect.search_column_values(table, column, str(term))
            for m in matches:
                if m != term:
                    findings.append(f"hr.{table}.{column}: {term!r} does not match; "
                                    f"the real value is {m!r}")
    findings = sorted(set(findings))[:8]
    detail = "; ".join(findings) if findings else "no literal mismatch found"
    return {"hints": "\n".join(findings) or None,
            "trace": [{"step": "probe", "detail": detail}]}


def repair(state: AgentState, client: LLMClient) -> dict:
    attempts = state.get("attempts", 0) + 1
    failure = f"{state.get('error','').value if state.get('error') else ''}: " \
              f"{state.get('error_detail') or ''}"
    previous = state.get("sql") or ""
    draft = client.repair(
        state["question"], state["schema_ctx"] or "", previous,
        failure, state.get("hints") or "", attempt=attempts,
        history=state.get("history") or "",
    )

    # A repair that produces the same SQL is not a repair. Stop rather than
    # spend the remaining attempts re-running a query we know fails.
    if _normalise(draft.sql) == _normalise(previous):
        return {
            "attempts": MAX_ATTEMPTS,
            "error": state.get("error"),
            "error_detail": f"repair produced identical SQL; {state.get('error_detail') or ''}",
            "trace": [{"step": f"repair #{attempts}",
                       "detail": "no change from the failed query — abandoning"}],
        }

    return {
        "sql": draft.sql, "reasoning": draft.reasoning, "attempts": attempts,
        "guard": None, "result": None, "error": None, "error_detail": None, "hints": None,
        "trace": [{"step": f"repair #{attempts}", "detail": draft.sql}],
    }


def explain_results(state: AgentState, client: LLMClient) -> dict:
    """Turn the rows into a sentence. Never let this step break a good answer."""
    r = state.get("result")
    if r is None or not r.ok or not r.rows:
        return {}
    try:
        text = client.explain(
            question=state["question"], sql=state.get("sql") or "",
            columns=r.columns, rows=r.rows, truncated=r.truncated,
        ).strip()
    except Exception as e:
        return {"trace": [{"step": "explain",
                            "detail": f"skipped — {type(e).__name__}: {e}"}]}
    if not text:
        return {"trace": [{"step": "explain", "detail": "skipped — empty response"}]}
    return {"explanation": text, "trace": [{"step": "explain", "detail": text[:110]}]}


def give_up(state: AgentState) -> dict:
    err = state.get("error")
    detail = state.get("error_detail") or ""
    if err == ErrorClass.ZERO_ROWS:
        note = "The query ran but matched nothing, and probing found no near-miss value."
    elif err in TERMINAL:
        note = f"Stopped without retrying: {err.value} is not a retryable failure. {detail}"
    else:
        note = f"Gave up after {state.get('attempts', 0)} repair attempts. Last failure: {detail}"
    return {"answer_note": note, "trace": [{"step": "give_up", "detail": note}]}


# ------------------------------------------------------------------- edges

def route_after_guard(state: AgentState) -> str:
    if state.get("guard") and state["guard"].ok:
        return "policy"
    if state.get("attempts", 0) >= MAX_ATTEMPTS:
        return "give_up"
    return "repair"


def route_after_policy(state: AgentState) -> str:
    if state.get("error") != ErrorClass.POLICY_VIOLATION:
        return "execute"
    if state.get("attempts", 0) >= MAX_ATTEMPTS:
        # Out of attempts: run it anyway and flag it, rather than returning nothing.
        return "execute"
    return "repair"


def route_after_execute(state: AgentState) -> str:
    err = state.get("error")
    if err is None:
        return "done"
    if err in TERMINAL:
        return "give_up"                       # never retry a timeout or a denial
    if err == ErrorClass.ZERO_ROWS:
        if state.get("attempts", 0) >= MAX_ATTEMPTS:
            return "give_up"
        return "probe_values"
    if err in REPAIRABLE and state.get("attempts", 0) < MAX_ATTEMPTS:
        return "repair"
    return "give_up"


def route_after_probe(state: AgentState) -> str:
    """Only worth repairing if the probe actually found something."""
    if state.get("hints"):
        return "repair"
    return "give_up"
