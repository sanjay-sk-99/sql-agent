"""AST-level validation for LLM-generated SQL.

Layer 2 of three (see ARCHITECTURE.md section 5). This layer must hold even if
the read-only role grant is misconfigured.

The central property: we return SQL *regenerated from the tree we inspected*,
never the model's original string. That closes the parser-differential class of
attack -- there is no gap between what was validated and what executes.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp

MAX_ROWS = 1000
ALLOWED_SCHEMA = "hr"
ALLOWED_TABLES = frozenset({
    "departments", "employees", "salaries",
    "attendance", "projects", "project_members",
})

# Rule 3: the only roots that are a readable query.
ALLOWED_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except)

# Rule 4: any of these anywhere in the tree is fatal. exp.Command is sqlglot's
# catch-all for statements it does not model (VACUUM, SET, some GRANTs) and
# carries raw text -- allowing it would allow arbitrary unparsed SQL.
FORBIDDEN_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter,
    exp.TruncateTable, exp.Grant, exp.Copy, exp.Merge, exp.Command,
)

# Rule 6: a denylist, deliberately the weak link. A function allowlist would
# mean enumerating every legitimate aggregate/date/string function in Postgres.
# Acceptable only because statement_timeout and the read-only role sit behind it.
DANGEROUS_FUNCS = frozenset({
    "pg_sleep", "pg_read_file", "pg_read_binary_file", "pg_ls_dir",
    "pg_stat_file", "lo_import", "lo_export", "dblink", "dblink_connect",
    "query_to_xml", "set_config", "pg_terminate_backend", "pg_cancel_backend",
    "pg_reload_conf", "pg_rotate_logfile", "copy_from_program",
})


@dataclass(frozen=True)
class GuardResult:
    ok: bool
    sql: str | None = None          # rewritten, LIMIT-injected, regenerated from AST
    reason: str | None = None       # rejection message -- feeds the repair node
    tables: frozenset[str] = frozenset()

    def __bool__(self) -> bool:
        return self.ok


def _reject(reason: str) -> GuardResult:
    return GuardResult(ok=False, reason=reason)


def _func_name(node: exp.Func) -> str:
    """sqlglot reports unknown functions as Anonymous with the name in `.this`."""
    if isinstance(node, exp.Anonymous):
        this = node.this
        return str(this).lower()
    try:
        return node.sql_name().lower()
    except Exception:
        return type(node).__name__.lower()


def check(sql: str) -> GuardResult:
    """Validate and rewrite generated SQL. Fails closed on anything unexpected."""

    # Rule 1 -- must parse. If sqlglot cannot model it, we cannot reason about
    # it, so we must not run it.
    try:
        statements = [s for s in sqlglot.parse(sql, dialect="postgres") if s is not None]
    except Exception as e:
        return _reject(f"could not parse SQL: {e}")

    # Rule 2 -- exactly one statement. Kills `SELECT 1; DROP TABLE ...`.
    if len(statements) != 1:
        return _reject(f"expected exactly 1 statement, got {len(statements)}")
    root = statements[0]

    # Rule 3 -- root must be a readable query, with no INTO and no row locks.
    if not isinstance(root, ALLOWED_ROOTS):
        return _reject(f"not a read query: root is {type(root).__name__}")
    if root.args.get("into"):
        return _reject("SELECT ... INTO creates a table")
    if root.args.get("locks"):
        return _reject("row locking (FOR UPDATE/SHARE) is not permitted")

    # Rule 4 -- no mutating node ANYWHERE. This is what catches Postgres
    # data-modifying CTEs, whose root is an innocent Select.
    for node in root.find_all(*FORBIDDEN_NODES):
        return _reject(f"{type(node).__name__.upper()} is not permitted")

    # Rule 5 -- table allowlist. Stops the schema leak that write-blocking
    # misses: information_schema and pg_catalog are pure reads.
    cte_names = {c.alias_or_name.lower() for c in root.find_all(exp.CTE)}
    seen: set[str] = set()
    for table in root.find_all(exp.Table):
        name = (table.name or "").lower()
        schema = (table.db or "").lower()
        if not name:
            return _reject("table-valued functions are not permitted in FROM")
        if name in cte_names and not schema:
            continue
        if schema and schema != ALLOWED_SCHEMA:
            return _reject(f"schema not permitted: {schema}")
        if name not in ALLOWED_TABLES:
            return _reject(f"unknown table: {table.sql(dialect='postgres')}")
        seen.add(name)

    # Rule 6 -- dangerous function denylist.
    for func in root.find_all(exp.Func):
        fname = _func_name(func)
        if fname in DANGEROUS_FUNCS:
            return _reject(f"function not permitted: {fname}")

    # Rule 7 -- cap the result set, then regenerate from the inspected tree.
    existing = root.args.get("limit")
    requested: int | None = None
    if existing is not None:
        try:
            requested = int(existing.expression.name)
        except (AttributeError, ValueError):
            requested = None  # non-literal LIMIT -- clamp it
    if requested is None or requested > MAX_ROWS:
        root.set("limit", exp.Limit(expression=exp.Literal.number(MAX_ROWS)))

    return GuardResult(
        ok=True,
        sql=root.sql(dialect="postgres"),
        tables=frozenset(seen),
    )
