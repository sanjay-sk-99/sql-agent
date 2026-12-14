"""Unit tests for explain_results -- no live DB or model needed.

The one node Phase 3 adds; it must never let an LLM hiccup break an
otherwise-successful answer.
"""
from __future__ import annotations

from sqlagent.agent.nodes import explain_results
from sqlagent.db.executor import QueryResult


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
