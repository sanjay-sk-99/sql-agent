"""Read the live schema as the OWNER role, so the agent role never needs
information_schema at query time -- which lets the guard reject it outright.
"""

from __future__ import annotations

from dataclasses import dataclass

import psycopg

from sqlagent.config import settings
from sqlagent.db.guard import ALLOWED_SCHEMA, ALLOWED_TABLES

# A text column with at most this many distinct values gets its values shown.
# This is what lets the model see 'Engineering' rather than guessing casing.
SAMPLE_CARDINALITY = 12


@dataclass(frozen=True)
class TableCard:
    name: str
    comment: str
    n_columns: int

    def line(self) -> str:
        return f"- {self.name}: {self.comment}"


def catalog() -> list[TableCard]:
    """The cheap always-in-context table list. ~20 tokens per table."""
    sql = """
        SELECT c.relname,
               COALESCE(obj_description(c.oid), ''),
               COUNT(a.attname)
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
        WHERE n.nspname = %s AND c.relkind = 'r'
        GROUP BY c.relname, c.oid
        ORDER BY c.relname
    """
    with psycopg.connect(settings.hrdb_owner_dsn) as conn:
        rows = conn.execute(sql, (ALLOWED_SCHEMA,)).fetchall()
    return [TableCard(r[0], r[1], r[2]) for r in rows]


def _columns(conn: psycopg.Connection, table: str) -> list[tuple[str, str, bool, str]]:
    sql = """
        SELECT a.attname,
               format_type(a.atttypid, a.atttypmod),
               a.attnotnull,
               COALESCE(col_description(a.attrelid, a.attnum), '')
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = %s AND c.relname = %s AND a.attnum > 0 AND NOT a.attisdropped
        ORDER BY a.attnum
    """
    return conn.execute(sql, (ALLOWED_SCHEMA, table)).fetchall()


def _foreign_keys(conn: psycopg.Connection, table: str) -> list[str]:
    sql = """
        SELECT pg_get_constraintdef(con.oid)
        FROM pg_constraint con
        JOIN pg_class c ON c.oid = con.conrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = %s AND c.relname = %s AND con.contype = 'f'
    """
    return [r[0] for r in conn.execute(sql, (ALLOWED_SCHEMA, table)).fetchall()]


def _sample_values(conn: psycopg.Connection, table: str, column: str) -> list[str] | None:
    """Distinct values for a low-cardinality text column, else None."""
    q = f'SELECT DISTINCT "{column}"::text FROM {ALLOWED_SCHEMA}."{table}" ' \
        f'WHERE "{column}" IS NOT NULL LIMIT {SAMPLE_CARDINALITY + 1}'
    try:
        vals = [r[0] for r in conn.execute(q).fetchall()]
    except Exception:
        return None
    if len(vals) > SAMPLE_CARDINALITY:
        return None
    return sorted(vals)


def get_schema(tables: list[str], with_samples: bool = False) -> str:
    """Detailed DDL for named tables.

    with_samples=False is the plain-DDL view the Phase 1 baseline sees.
    with_samples=True adds real column values and is a Phase 2 tool capability.
    """
    wanted = [t for t in tables if t in ALLOWED_TABLES]
    if not wanted:
        wanted = sorted(ALLOWED_TABLES)

    out: list[str] = []
    with psycopg.connect(settings.hrdb_owner_dsn) as conn:
        for table in wanted:
            cols = _columns(conn, table)
            out.append(f"TABLE {ALLOWED_SCHEMA}.{table}")
            for name, dtype, notnull, comment in cols:
                bits = [f"  {name} {dtype}"]
                if notnull:
                    bits.append("NOT NULL")
                line = " ".join(bits)
                if comment:
                    line += f"   -- {comment}"
                if with_samples and dtype in ("text", "character(1)", "character(3)"):
                    vals = _sample_values(conn, table, name)
                    if vals:
                        shown = ", ".join(repr(v) for v in vals)
                        line += f"\n      VALUES: {shown}"
                out.append(line)
            for fk in _foreign_keys(conn, table):
                out.append(f"  {fk}")
            out.append("")
    return "\n".join(out).rstrip()


def search_column_values(table: str, column: str, term: str, limit: int = 8) -> list[str]:
    """Fuzzy-match real values in a column.

    The fix for the commonest silent failure: correct SQL whose literal matches
    nothing, because the question said 'engineering' and the column holds
    'Engineering'.
    """
    if table not in ALLOWED_TABLES:
        return []
    q = (
        f'SELECT DISTINCT "{column}"::text AS v FROM {ALLOWED_SCHEMA}."{table}" '
        f'WHERE "{column}"::text ILIKE %s ORDER BY v LIMIT {int(limit)}'
    )
    try:
        with psycopg.connect(settings.hrdb_owner_dsn) as conn:
            return [r[0] for r in conn.execute(q, (f"%{term}%",)).fetchall()]
    except Exception:
        return []


def text_columns() -> list[tuple[str, str]]:
    """Every (table, column) a WHERE literal could plausibly target."""
    sql = """
        SELECT c.relname, a.attname
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = %s AND c.relkind = 'r'
          AND a.attnum > 0 AND NOT a.attisdropped
          AND format_type(a.atttypid, a.atttypmod) LIKE ANY (ARRAY['text','character%%'])
        ORDER BY 1, 2
    """
    with psycopg.connect(settings.hrdb_owner_dsn) as conn:
        return [(r[0], r[1]) for r in conn.execute(sql, (ALLOWED_SCHEMA,)).fetchall()]
