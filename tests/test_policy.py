"""Business invariants as executable checks.

Where test_guard.py asks "is this safe?", this asks "is this correct for our
data?". Both encode rules that must not depend on the model's attention span.
"""

import pytest

from sqlagent.db.policy import check

CLEAN = (
    "SELECT e.full_name, s.amount_cents / 100.0 AS usd "
    "FROM hr.employees e "
    "JOIN hr.salaries s ON s.employee_id = e.id AND s.end_date IS NULL "
    "WHERE e.status = 'A'"
)

MUST_FLAG = [
    ("SELECT d.name, COUNT(*) FROM hr.employees e "
     "JOIN hr.departments d ON d.id = e.dept_id GROUP BY 1",
     "status", "employees without a status filter"),
    ("SELECT e.full_name FROM hr.employees e "
     "JOIN hr.salaries s ON s.employee_id = e.id WHERE e.status = 'A'",
     "end_date", "salaries without effective dating"),
    ("SELECT SUM(s.amount_cents) FROM hr.salaries s WHERE s.end_date IS NULL",
     "100.0", "money output without conversion"),
    ("SELECT COUNT(*) FROM hr.project_members pm "
     "JOIN hr.employees e ON e.id = pm.employee_id WHERE e.status = 'A'",
     "DISTINCT", "fan-out counted with COUNT(*)"),
    ("SELECT COUNT(*) FROM hr.employees WHERE e.status = 'A'",
     "FROM or JOIN", "qualifier used without a matching FROM/JOIN alias"),
]


@pytest.mark.parametrize("sql,needle,label", MUST_FLAG, ids=[l for *_, l in MUST_FLAG])
def test_must_flag(sql, needle, label):
    result = check(sql)
    assert not result.ok, f"policy missed: {label}"
    assert needle in result.message, (
        f"violation message must name the fix ({needle!r}): {result.message}"
    )


def test_clean_query_passes():
    assert check(CLEAN).ok, check(CLEAN).message


def test_count_distinct_is_recognised():
    """sqlglot models COUNT(DISTINCT x) as Count(this=Distinct), not args['distinct'].

    Getting this wrong made the check silently never fire.
    """
    ok = check(
        "SELECT COUNT(DISTINCT pm.employee_id) FROM hr.project_members pm "
        "JOIN hr.employees e ON e.id = pm.employee_id WHERE e.status = 'A'"
    )
    assert ok.ok, ok.message


def test_scaled_money_passes():
    assert check("SELECT SUM(s.amount_cents) / 100.0 FROM hr.salaries s "
                 "WHERE s.end_date IS NULL").ok


def test_unparseable_sql_defers_to_guard():
    """Policy must not duplicate the guard's job, or errors get double-reported."""
    assert check("this is not sql at all ;;;").ok


def test_unconverted_cents_in_an_inner_subquery_does_not_count():
    """A subquery can legitimately keep a *_cents column unconverted when it's
    only used internally (e.g. matched against another cents column in a join
    condition) and never reaches the final output.

    Checking every SELECT in the tree instead of just the outermost one made
    this false-positive: a query whose displayed column WAS correctly divided
    still got flagged because of an inner, undisplayed MAX(amount_cents).
    """
    ok = check(
        "SELECT d.name, e.full_name, s.amount_cents / 100.0 "
        "FROM (SELECT e2.dept_id, MAX(s2.amount_cents) AS max_amount "
        "      FROM hr.employees e2 JOIN hr.salaries s2 "
        "      ON s2.employee_id = e2.id AND s2.end_date IS NULL "
        "      WHERE e2.status = 'A' GROUP BY e2.dept_id) top_sal "
        "JOIN hr.departments d ON d.id = top_sal.dept_id "
        "JOIN hr.employees e ON e.dept_id = d.id AND e.status = 'A' "
        "JOIN hr.salaries s ON s.employee_id = e.id AND s.end_date IS NULL "
        "AND s.amount_cents = top_sal.max_amount"
    )
    assert ok.ok, ok.message


def test_unconverted_cents_in_the_final_output_still_flagged():
    """The narrowed check must still catch the real mistake: a *_cents column
    that IS part of what's actually displayed, via a scalar subquery."""
    ok = check(
        "SELECT e.full_name, "
        "(SELECT MAX(s.amount_cents) FROM hr.salaries s WHERE s.employee_id = e.id) "
        "FROM hr.employees e"
    )
    assert not ok.ok
    assert "100.0" in ok.message


def test_violation_message_tells_the_model_what_to_add():
    """The repair loop is only effective when feedback is specific."""
    msg = check("SELECT COUNT(*) FROM hr.employees e").message
    assert "e.status = 'A'" in msg
