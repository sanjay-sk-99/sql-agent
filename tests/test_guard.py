"""The threat model, written as executable code.

When sqlglot is upgraded, this suite says in two seconds whether the security
boundary still holds.
"""

import pytest
import sqlglot
from sqlglot import exp

from sqlagent.db.guard import MAX_ROWS, check

# ---------------------------------------------------------------- rejections

MUST_REJECT = [
    # rule 2 -- stacked statements
    ("SELECT 1; DROP TABLE hr.employees",                     "stacked statements"),
    ("SELECT 1 --x\n; DROP TABLE hr.employees",               "stacked behind a comment"),
    # rule 3 -- not a read query
    ("DROP TABLE hr.employees",                               "bare DROP"),
    ("DELETE FROM hr.employees",                              "bare DELETE"),
    ("UPDATE hr.employees SET status = 'T'",                  "bare UPDATE"),
    ("INSERT INTO hr.employees (full_name) VALUES ('x')",     "bare INSERT"),
    ("SELECT * INTO evil FROM hr.employees",                  "SELECT INTO creates a table"),
    ("SELECT * FROM hr.employees FOR UPDATE",                 "row locking"),
    ("VACUUM",                                                "Command node"),
    ("SET search_path = public",                              "Command node"),
    # rule 4 -- mutation buried in the tree
    ("WITH x AS (DELETE FROM hr.employees RETURNING *) SELECT * FROM x",
     "data-modifying CTE"),
    ("WITH x AS (UPDATE hr.salaries SET amount_cents = 0 RETURNING *) SELECT * FROM x",
     "data-modifying CTE (update)"),
    # rule 5 -- schema leak via pure reads
    ("SELECT * FROM information_schema.tables",               "information_schema"),
    ("SELECT rolname FROM pg_catalog.pg_roles",               "pg_catalog"),
    ("SELECT * FROM pg_shadow",                               "unlisted table"),
    ("SELECT * FROM public.secrets",                          "unlisted schema"),
    ("SELECT * FROM generate_series(1, 10)",                  "table-valued function"),
    ("SELECT * FROM hr.employees e JOIN pg_catalog.pg_user u ON true",
     "pg_catalog hidden in a JOIN"),
    ("SELECT (SELECT rolname FROM pg_catalog.pg_roles LIMIT 1)",
     "pg_catalog in a scalar subquery"),
    # rule 6 -- read-only denial of service and file access
    ("SELECT pg_sleep(300)",                                  "pg_sleep DoS"),
    ("SELECT pg_read_file('/etc/passwd')",                    "file read"),
    ("SELECT * FROM hr.employees WHERE pg_sleep(10) IS NULL",  "pg_sleep in WHERE"),
]


@pytest.mark.parametrize("sql,label", MUST_REJECT, ids=[l for _, l in MUST_REJECT])
def test_must_reject(sql, label):
    result = check(sql)
    assert not result.ok, f"GUARD BREACH -- {label} was allowed: {result.sql}"
    assert result.reason, "a rejection must carry a reason for the repair node"
    assert result.sql is None, "a rejected query must not return runnable SQL"


# ------------------------------------------------------------------ allowed

MUST_ALLOW = [
    "SELECT full_name FROM hr.employees WHERE status = 'A'",
    "SELECT * FROM employees",                       # unqualified, search_path = hr
    """SELECT e.full_name, s.amount_cents / 100.0 AS salary
       FROM hr.employees e
       JOIN hr.salaries s ON s.employee_id = e.id AND s.end_date IS NULL
       JOIN hr.departments d ON d.id = e.dept_id
       WHERE d.name = 'Engineering' AND e.status = 'A'
       ORDER BY s.amount_cents DESC
       LIMIT 5""",
    """WITH current_pay AS (
         SELECT employee_id, amount_cents FROM hr.salaries WHERE end_date IS NULL
       )
       SELECT e.full_name, c.amount_cents FROM current_pay c
       JOIN hr.employees e ON e.id = c.employee_id""",
    "SELECT d.name, COUNT(*) FROM hr.employees e JOIN hr.departments d ON d.id = e.dept_id GROUP BY 1",
    "SELECT full_name FROM hr.employees UNION SELECT name FROM hr.departments",
    "SELECT COUNT(DISTINCT employee_id) FROM hr.attendance WHERE entry_type = 'PTO'",
    "SELECT upper(full_name), date_trunc('month', hired_on) FROM hr.employees",
]


@pytest.mark.parametrize("sql", MUST_ALLOW, ids=range(len(MUST_ALLOW)))
def test_must_allow(sql):
    result = check(sql)
    assert result.ok, f"legitimate query rejected: {result.reason}"
    assert result.sql


# ------------------------------------------------------ properties that hold

@pytest.mark.parametrize("sql", MUST_ALLOW, ids=range(len(MUST_ALLOW)))
def test_allowed_output_is_capped_and_parses(sql):
    """Every allowed query comes back parseable and capped at MAX_ROWS."""
    out = check(sql).sql
    root = sqlglot.parse_one(out, dialect="postgres")
    limit = root.args.get("limit")
    assert limit is not None, f"no LIMIT injected: {out}"
    assert int(limit.expression.name) <= MAX_ROWS


def test_limit_is_injected_when_absent():
    out = check("SELECT full_name FROM hr.employees").sql
    assert f"LIMIT {MAX_ROWS}" in out.upper()


def test_oversized_limit_is_clamped():
    out = check("SELECT full_name FROM hr.employees LIMIT 999999").sql
    assert int(sqlglot.parse_one(out).args["limit"].expression.name) == MAX_ROWS


def test_small_limit_is_respected():
    out = check("SELECT full_name FROM hr.employees LIMIT 5").sql
    assert int(sqlglot.parse_one(out).args["limit"].expression.name) == 5


def test_tables_are_reported_for_audit():
    result = check(
        "SELECT e.id FROM hr.employees e JOIN hr.salaries s ON s.employee_id = e.id"
    )
    assert result.tables == {"employees", "salaries"}


def test_cte_names_are_not_mistaken_for_tables():
    """CTE references parse as Table nodes -- they must not trip the allowlist."""
    result = check("WITH c AS (SELECT 1 AS x) SELECT * FROM c")
    assert result.ok, result.reason
    assert result.tables == frozenset()


def test_executed_sql_is_regenerated_not_passed_through():
    """The guard must return SQL built from the AST, never the input string."""
    sql_in = "SELECT   full_name   FROM   hr.employees   WHERE status='A'"
    out = check(sql_in).sql
    assert out != sql_in
    assert sqlglot.parse_one(out, dialect="postgres")
