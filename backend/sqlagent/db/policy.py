"""Semantic policy checks -- business invariants enforced on the AST.

The guard asks "is this safe?". Policy asks "is this CORRECT for our data?".

Both exist for the same reason: a rule you can verify mechanically should not
be delegated to the model's attention span. Prose rules in a prompt are
followed probabilistically; an AST check is followed every time.

Each violation carries the exact fix, which is what makes the repair loop
effective -- the model is told precisely what to add, not just that it failed.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp

MONEY_COLUMNS = {"amount_cents", "budget_cents"}


@dataclass(frozen=True)
class PolicyResult:
    ok: bool
    violations: tuple[str, ...] = ()

    @property
    def message(self) -> str:
        return " ".join(self.violations)


def _column_names(tree: exp.Expression) -> set[str]:
    return {c.name.lower() for c in tree.find_all(exp.Column)}


def _table_names(tree: exp.Expression) -> set[str]:
    return {t.name.lower() for t in tree.find_all(exp.Table) if t.name}


def _available_qualifiers(tree: exp.Expression) -> set[str]:
    """Alias (or bare name, if unaliased) of every table/subquery introduced."""
    names: set[str] = set()
    for t in tree.find_all(exp.Table):
        if t.alias:
            names.add(t.alias.lower())
        elif t.name:
            names.add(t.name.lower())
    for sq in tree.find_all(exp.Subquery):
        if sq.alias:
            names.add(sq.alias.lower())
    return names


def _unresolved_qualifiers(tree: exp.Expression) -> set[str]:
    """Qualifiers like the `e` in `e.status` that name no FROM/JOIN item."""
    available = _available_qualifiers(tree)
    used = {c.table.lower() for c in tree.find_all(exp.Column) if c.table}
    return used - available


def _output_projections(tree: exp.Expression) -> list[exp.Expression]:
    """The final, displayed SELECT's own projections -- not an inner subquery's.

    A subquery can legitimately leave a *_cents column unconverted (e.g. to
    compare it against another cents column in a join condition) as long as
    it never reaches the output. Only what the outermost query actually
    projects should be checked.
    """
    if isinstance(tree, exp.Select):
        return list(tree.expressions)
    if isinstance(tree, (exp.Union, exp.Intersect, exp.Except)):
        return _output_projections(tree.left) + _output_projections(tree.right)
    return []


def _unscaled_money(tree: exp.Expression) -> bool:
    """True if a *_cents column is output without being divided."""
    for projection in _output_projections(tree):
        for col in projection.find_all(exp.Column):
            if col.name.lower() not in MONEY_COLUMNS:
                continue
            node, scaled = col, False
            while node is not None and node is not projection.parent:
                if isinstance(node, exp.Div):
                    scaled = True
                    break
                node = node.parent
            if not scaled:
                return True
    return False


def check(sql: str) -> PolicyResult:
    try:
        tree = sqlglot.parse_one(sql, dialect="postgres")
    except Exception:
        return PolicyResult(ok=True)   # the guard owns parse failures

    tables, columns = _table_names(tree), _column_names(tree)
    violations: list[str] = []

    bad_qualifiers = _unresolved_qualifiers(tree)
    if bad_qualifiers:
        violations.append(
            f"This query uses the table alias(es) {', '.join(sorted(bad_qualifiers))} "
            "but never introduces them in a FROM or JOIN clause. "
            "Add the alias to the table it refers to, e.g.  FROM hr.employees e  "
            "or  JOIN hr.salaries s ON ... -- do not use a qualifier unless the "
            "table is aliased with that exact letter."
        )

    if "employees" in tables and "status" not in columns:
        violations.append(
            "This query reads hr.employees but has no status filter. "
            "Add  AND e.status = 'A'  to the WHERE clause."
        )

    if "salaries" in tables and "end_date" not in columns:
        violations.append(
            "This query joins hr.salaries but does not filter effective dating, "
            "so each employee appears once per historical salary row. "
            "Add  AND s.end_date IS NULL  to the salaries join."
        )

    if "project_members" in tables:
        # sqlglot models COUNT(DISTINCT x) as Count(this=Distinct(...)),
        # NOT as args["distinct"] -- which is always None. Verified, not assumed.
        has_distinct = any(
            isinstance(c.this, exp.Distinct) for c in tree.find_all(exp.Count)
        )
        if any(isinstance(c, exp.Count) for c in tree.find_all(exp.Count)) and not has_distinct:
            violations.append(
                "This query counts over hr.project_members, which fans out one row "
                "per membership. Use COUNT(DISTINCT ...) instead of COUNT(...)."
            )

    if _unscaled_money(tree):
        violations.append(
            "This query outputs a *_cents column without converting it. "
            "Divide by 100.0 to produce dollars."
        )

    return PolicyResult(ok=not violations, violations=tuple(violations))
