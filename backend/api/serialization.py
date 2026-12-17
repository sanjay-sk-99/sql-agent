"""Turning Python objects into the plain JSON this API sends over SSE.

Dataclasses (GuardResult, QueryResult) and ErrorClass never cross this
boundary directly -- only the fields a browser actually needs, extracted by
hand into plain dicts/lists/strings.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from sqlagent.db.executor import QueryResult


def _json_default(obj: object):
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    raise TypeError(f"not JSON serializable: {type(obj)!r}")


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, default=_json_default)}\n\n"


def _serialize_result(result: QueryResult | None) -> dict | None:
    if result is None:
        return None
    return {"columns": result.columns, "rows": result.rows, "truncated": result.truncated}
