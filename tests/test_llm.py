"""Pure-function tests for the explain() and history prompt builders -- no LLM, no DB."""
from sqlagent.llm import (
    MAX_EXPLAIN_ROWS, MAX_HISTORY_TURNS, Turn, _explain_prompt,
    _repair_prompt, _user_prompt, render_history,
)


def test_small_result_has_no_truncation_note():
    prompt = _explain_prompt("q", "SELECT 1", ["n"], [(53,)], truncated=False)
    assert "showing first" not in prompt


def test_large_result_is_sampled_and_noted():
    rows = [(i,) for i in range(500)]
    prompt = _explain_prompt("q", "SELECT 1", ["n"], rows, truncated=False)
    assert f"showing first {MAX_EXPLAIN_ROWS} of 500" in prompt


def test_executor_truncated_flag_is_surfaced_even_if_sample_fits():
    rows = [(i,) for i in range(5)]
    prompt = _explain_prompt("q", "SELECT 1", ["n"], rows, truncated=True)
    assert "database had more" in prompt


def test_render_history_empty():
    assert render_history([]) == ""


def test_render_history_caps_to_most_recent_turns():
    turns = [Turn(f"q{i}", f"s{i}", f"a{i}") for i in range(MAX_HISTORY_TURNS + 2)]
    rendered = render_history(turns)
    assert "q0" not in rendered
    assert f"q{MAX_HISTORY_TURNS + 1}" in rendered


def test_render_history_includes_question_sql_and_answer():
    rendered = render_history([Turn("how many are active?", "SELECT COUNT(*)...", "53 are active.")])
    assert "Q: how many are active?" in rendered
    assert "SQL: SELECT COUNT(*)..." in rendered
    assert "A: 53 are active." in rendered


def test_user_prompt_includes_history_when_given():
    prompt = _user_prompt("q2", "SCHEMA", history="Q: q1\nSQL: s1\nA: a1")
    assert "Previous conversation" in prompt
    assert "q1" in prompt


def test_user_prompt_omits_history_block_when_empty():
    prompt = _user_prompt("q2", "SCHEMA", history="")
    assert "Previous conversation" not in prompt


def test_repair_prompt_includes_history_when_given():
    prompt = _repair_prompt("q2", "SCHEMA", "SELECT 1", "failure", history="Q: q1\nSQL: s1\nA: a1")
    assert "Previous conversation" in prompt


def test_repair_prompt_omits_history_block_when_empty():
    prompt = _repair_prompt("q2", "SCHEMA", "SELECT 1", "failure")
    assert "Previous conversation" not in prompt
