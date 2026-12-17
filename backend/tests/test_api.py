"""Pure-function tests for the API's JSON/SSE helpers and session store --
no live DB, model, or running server needed."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from api import sessions
from api.serialization import _json_default, _serialize_result, _sse
from sqlagent.db.executor import QueryResult


def test_json_default_handles_decimal():
    assert _json_default(Decimal("1530.00")) == 1530.0


def test_json_default_handles_date():
    assert _json_default(date(2026, 1, 1)) == "2026-01-01"


def test_json_default_raises_on_truly_unserializable():
    with pytest.raises(TypeError):
        _json_default(object())


def test_sse_frames_a_payload_as_one_data_line():
    assert _sse({"a": 1}) == 'data: {"a": 1}\n\n'


def test_serialize_result_none():
    assert _serialize_result(None) is None


def test_serialize_result_extracts_the_three_fields():
    result = QueryResult(columns=["n"], rows=[(1,)], truncated=False)
    assert _serialize_result(result) == {"columns": ["n"], "rows": [(1,)], "truncated": False}


def test_get_turns_returns_the_same_list_on_a_second_call():
    sessions.clear("t-test-1")
    first = sessions.get_turns("t-test-1")
    first.append("marker")
    assert sessions.get_turns("t-test-1") == ["marker"]


def test_clear_empties_a_session():
    sessions.get_turns("t-test-2").append("marker")
    sessions.clear("t-test-2")
    assert sessions.get_turns("t-test-2") == []
