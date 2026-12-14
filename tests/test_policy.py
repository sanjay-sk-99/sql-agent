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


def test_violation_message_tells_the_model_what_to_add():
    """The repair loop is only effective when feedback is specific."""
    msg = check("SELECT COUNT(*) FROM hr.employees e").message
    assert "e.status = 'A'" in msg
