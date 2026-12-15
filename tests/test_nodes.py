"""Unit tests for explain_results and history-forwarding -- no live DB or model needed.

explain_results is the one node Phase 3 adds; it must never let an LLM hiccup
break an otherwise-successful answer. The history-forwarding tests are
Phase 4's: a follow-up question only works if draft_sql/repair actually pass
state["history"] through to the client.
"""
from __future__ import annotations

from sqlagent.agent import nodes
from sqlagent.agent.nodes import draft_sql, execute, explain_results, repair
from sqlagent.agent.state import ErrorClass
from sqlagent.db.executor import QueryResult
from sqlagent.llm import SqlDraft


class _StubClient:
    """Minimal LLMClient stand-in -- only explain() is exercised here."""

    def __init__(self, reply: str = "", raises: Exception | None = None):
        self.reply = reply
        self.raises = raises
        self.calls: list[dict] = []

    def explain(self, question, sql, columns, rows, truncated):
        self.calls.append({"question": question, "sql": sql, "columns": columns,
                            "rows": rows, "truncated": truncated})
        if self.raises:
            raise self.raises
        return self.reply


def _state(rows=None, columns=("n",), sql="SELECT 1", truncated=False):
    rows = rows if rows is not None else [(53,)]
    return {
        "question": "how many employees are active?",
        "sql": sql,
        "result": QueryResult(columns=list(columns), rows=rows, truncated=truncated),
        "trace": [],
    }


def test_sets_explanation_on_success():
    client = _StubClient(reply="53 employees are currently active.")
    out = explain_results(_state(), client=client)
    assert out["explanation"] == "53 employees are currently active."
    assert out["trace"][0]["step"] == "explain"
    assert client.calls[0]["question"] == "how many employees are active?"


def test_degrades_gracefully_on_llm_error():
    client = _StubClient(raises=RuntimeError("connection refused"))
    out = explain_results(_state(), client=client)
    assert "explanation" not in out
    assert "connection refused" in out["trace"][0]["detail"]


def test_degrades_gracefully_on_empty_reply():
    client = _StubClient(reply="   ")
    out = explain_results(_state(), client=client)
    assert "explanation" not in out
    assert "empty response" in out["trace"][0]["detail"]


def test_skips_cleanly_when_there_is_no_successful_result():
    client = _StubClient(reply="should never be called")
    out = explain_results({"question": "q", "result": None, "trace": []}, client=client)
    assert out == {}
    assert client.calls == []


def test_passes_full_row_list_through_unmodified():
    # Sampling/truncation is the prompt builder's job (llm.py), not the node's --
    # the node must hand over everything it has.
    rows = [(i,) for i in range(500)]
    client = _StubClient(reply="500 rows of nonsense.")
    explain_results(_state(rows=rows), client=client)
    assert len(client.calls[0]["rows"]) == 500


class _DraftRepairStub:
    """Minimal LLMClient stand-in -- only draft_sql()/repair() are exercised here."""

    def __init__(self):
        self.draft_calls: list[dict] = []
        self.repair_calls: list[dict] = []

    def draft_sql(self, question, schema, history=""):
        self.draft_calls.append({"question": question, "schema": schema, "history": history})
        return SqlDraft(sql="SELECT 1", reasoning="stub")

    def repair(self, question, schema, sql, failure, hints="", attempt=1, history=""):
        self.repair_calls.append({"question": question, "history": history})
        return SqlDraft(sql="SELECT 2", reasoning="stub")


def test_draft_sql_forwards_history_to_client():
    client = _DraftRepairStub()
    state = {"question": "what about just engineering?", "schema_ctx": "SCHEMA",
             "history": "Q: how many are active?\nSQL: ...\nA: 53 are active."}
    draft_sql(state, client=client)
    assert client.draft_calls[0]["history"] == state["history"]


def test_draft_sql_forwards_empty_history_when_absent():
    client = _DraftRepairStub()
    draft_sql({"question": "q", "schema_ctx": "SCHEMA"}, client=client)
    assert client.draft_calls[0]["history"] == ""


def test_repair_forwards_history_to_client():
    client = _DraftRepairStub()
    state = {"question": "what about just engineering?", "schema_ctx": "SCHEMA",
             "sql": "SELECT bad", "error": None, "error_detail": "boom",
             "attempts": 0, "history": "Q: q1\nSQL: s1\nA: a1"}
    repair(state, client=client)
    assert client.repair_calls[0]["history"] == state["history"]


def test_execute_clears_stale_error_on_success(monkeypatch):
    """route_after_policy runs a query anyway once repairs are exhausted
    (nodes.py's 'run it anyway and flag it' branch). If execute() doesn't
    clear that leftover error on success, route_after_execute misreads a
    good result as a failure and gives up instead of returning it.
    """
    monkeypatch.setattr(
        nodes.executor, "run",
        lambda guard: QueryResult(columns=["n"], rows=[(1,)]),
    )
    state = {"guard": object(), "error": ErrorClass.POLICY_VIOLATION,
             "error_detail": "stale violation from before repairs ran out"}
    out = execute(state)
    assert out["error"] is None
    assert out["error_detail"] is None
    assert out["result"].rows == [(1,)]
