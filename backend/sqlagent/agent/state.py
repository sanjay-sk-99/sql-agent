"""The shared whiteboard. Every node reads from it and writes to it;
nodes never call each other directly.

Keep this serializable -- Phase 4's checkpointer writes it to Postgres.
Connections and LLM clients are resources, not state.
"""

from __future__ import annotations

import operator
from enum import StrEnum
from typing import Annotated, TypedDict

from sqlagent.db.executor import QueryResult
from sqlagent.db.guard import GuardResult


class ErrorClass(StrEnum):
    """What went wrong, and therefore what to do about it."""

    GUARD_REJECT = "guard_reject"          # repairable: feed guard.reason back
    POLICY_VIOLATION = "policy_violation"  # repairable: business invariant broken
    UNDEFINED_COLUMN = "undefined_column"  # repairable: re-show schema
    UNDEFINED_TABLE = "undefined_table"    # repairable: re-show schema
    SYNTAX = "syntax"                      # repairable: feed parser message back
    ZERO_ROWS = "zero_rows"                # not an error: probe real values
    TIMEOUT = "timeout"                    # terminal: never retry the same query
    PERMISSION = "permission"              # terminal: hard stop
    OTHER = "other"                        # repairable once


TERMINAL = {ErrorClass.TIMEOUT, ErrorClass.PERMISSION}
REPAIRABLE = {
    ErrorClass.GUARD_REJECT, ErrorClass.POLICY_VIOLATION, ErrorClass.UNDEFINED_COLUMN,
    ErrorClass.UNDEFINED_TABLE, ErrorClass.SYNTAX, ErrorClass.OTHER,
}

MAX_ATTEMPTS = 2


class Event(TypedDict):
    """One line of the agent trace. Phase 5 streams these over SSE."""

    step: str
    detail: str


class AgentState(TypedDict, total=False):
    question: str

    schema_ctx: str | None       # DDL + sample values + semantic layer
    hints: str | None            # value-probe findings fed into a repair
    history: str | None          # rendered prior turns, for follow-up questions

    sql: str | None
    reasoning: str | None
    guard: GuardResult | None
    result: QueryResult | None

    error: ErrorClass | None
    error_detail: str | None
    attempts: int

    answer_note: str | None      # why we gave up, when we did
    explanation: str | None      # plain-English summary of a successful result

    # Reducer: appends instead of overwriting, so the trace survives the loop.
    trace: Annotated[list[Event], operator.add]
