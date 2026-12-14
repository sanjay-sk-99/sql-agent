"""Layer 3: execution limits. Runs ONLY guard-approved SQL, as the read-only role."""

from __future__ import annotations

from dataclasses import dataclass, field

import psycopg

from sqlagent.config import settings
from sqlagent.db.guard import GuardResult

MAX_CELL_CHARS = 2000


@dataclass
class QueryResult:
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    error: str | None = None
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None


def run(guard: GuardResult) -> QueryResult:
    """Execute validated SQL. Refuses anything the guard did not approve."""
    if not guard.ok or not guard.sql:
        raise ValueError("executor received SQL the guard did not approve")

    try:
        with psycopg.connect(settings.hrdb_agent_dsn) as conn:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute(f"SET LOCAL statement_timeout = {settings.statement_timeout_ms}")
                cur.execute(guard.sql)
                cols = [d.name for d in (cur.description or [])]
                rows = cur.fetchmany(settings.max_rows)
                truncated = len(rows) == settings.max_rows and cur.fetchone() is not None
    except psycopg.Error as e:
        return QueryResult(error=f"{type(e).__name__}: {str(e).strip()}")

    clipped = [
        tuple(
            v[:MAX_CELL_CHARS] + "..." if isinstance(v, str) and len(v) > MAX_CELL_CHARS else v
            for v in row
        )
        for row in rows
    ]
    return QueryResult(columns=cols, rows=clipped, truncated=truncated)
