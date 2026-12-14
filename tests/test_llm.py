"""Pure-function tests for the explain() prompt builder -- no LLM, no DB."""
from sqlagent.llm import MAX_EXPLAIN_ROWS, _explain_prompt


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
