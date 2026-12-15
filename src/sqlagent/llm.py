"""Provider-agnostic LLM access.

Phase 1 needs draft_sql only. repair() and explain() arrive in Phases 2 and 3.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel, Field

from sqlagent.config import settings

SQL_SCHEMA = {
    "type": "object",
    "properties": {
        "sql": {"type": "string", "description": "A single PostgreSQL SELECT statement."},
        "reasoning": {"type": "string", "description": "One sentence on the approach."},
    },
    "required": ["sql", "reasoning"],
}


class SqlDraft(BaseModel):
    sql: str
    reasoning: str = Field(default="")


SYSTEM = (
    "You translate questions into PostgreSQL SELECT queries.\n"
    "Rules:\n"
    "- Return exactly one SELECT statement. Never INSERT, UPDATE, DELETE or DDL.\n"
    "- Use only the tables and columns given in the schema.\n"
    "- Schema-qualify every table as hr.<table>.\n"
    "- Select ONLY the columns the question asks for. If it asks for people and\n"
    "  their pay, return the name and the pay -- not ids, not emails, not extras.\n"
    "- If the question ranks or orders by a value (highest, most, top N, lowest),\n"
    "  include that value as an output column -- it is being asked for even when\n"
    "  not named explicitly, since it is what makes the ranking checkable.\n"
    "- If 'Previous conversation' is given, use it to resolve references like\n"
    "  'they', 'that department', or 'what about' -- answer only the NEW\n"
    "  question, do not repeat the old one's rows.\n"
    "- Follow every BUSINESS RULE given. They override what column names suggest.\n"
    "- Return JSON with keys 'sql' and 'reasoning'.\n"
    "\nBefore returning, check your query against this list:\n"
    "  1. Does it touch hr.employees? Then it needs WHERE e.status = 'A'.\n"
    "  2. Does it join hr.salaries? Then that join needs AND s.end_date IS NULL.\n"
    "  3. Does it output money? Then it needs / 100.0.\n"
    "Fix any that are missing before you answer."
)


def _history_block(history: str) -> str:
    return f"Previous conversation:\n{history}\n\n" if history else ""


def _user_prompt(question: str, schema: str, history: str = "") -> str:
    return (f"Schema:\n{schema}\n\n{_history_block(history)}"
            f"Question: {question}\n\nWrite the SQL.")


REPAIR_SYSTEM = (
    "You fix a PostgreSQL query that failed.\n"
    "Rules:\n"
    "- Return exactly one corrected SELECT statement.\n"
    "- The failure message tells you what is wrong. Address it directly.\n"
    "- Do not repeat the same query. Change the exact thing the failure names.\n"
    "- If a column does not exist, find the right table for it in the schema.\n"
    "- If the question ranks or orders by a value (highest, most, top N, lowest),\n"
    "  the output must include that value as a column.\n"
    "- If 'Previous conversation' is given, use it to resolve references like\n"
    "  'they', 'that department', or 'what about' -- answer only the NEW\n"
    "  question, do not repeat the old one's rows.\n"
    "- Return JSON with keys 'sql' and 'reasoning'.\n"
    "\nBefore returning, check your query against this list:\n"
    "  1. Does it touch hr.employees? Then it needs WHERE e.status = 'A'.\n"
    "  2. Does it join hr.salaries? Then that join needs AND s.end_date IS NULL.\n"
    "  3. Does it output money? Then it needs / 100.0.\n"
    "Fix any that are missing before you answer."
)


def _repair_prompt(question: str, schema: str, sql: str, failure: str,
                    hints: str = "", history: str = "") -> str:
    extra = f"\n\nLookups performed:\n{hints}" if hints else ""
    return (
        f"Schema:\n{schema}\n\n{_history_block(history)}"
        f"Question: {question}\n\n"
        f"This query failed:\n{sql}\n\n"
        f"Failure:\n{failure}{extra}\n\n"
        "Write the corrected SQL."
    )


MAX_HISTORY_TURNS = 3


@dataclass
class Turn:
    question: str
    sql: str
    explanation: str


def render_history(turns: list[Turn]) -> str:
    """Last few turns as compact Q/SQL/A blocks -- bounded, so it never
    crowds out the schema/semantic-layer rules the way an unbounded
    transcript would."""
    recent = turns[-MAX_HISTORY_TURNS:]
    return "\n\n".join(
        f"Q: {t.question}\nSQL: {t.sql}\nA: {t.explanation}" for t in recent
    )


MAX_EXPLAIN_ROWS = 20
MAX_EXPLAIN_CELL_CHARS = 200

EXPLAIN_SYSTEM = (
    "You summarise a SQL query's result for someone who cannot read SQL.\n"
    "Rules:\n"
    "- Write exactly one sentence, plain English, no markdown.\n"
    "- State the actual number or fact the rows show -- do not say 'the data shows'.\n"
    "- If the result note says rows were truncated or partial, say so (e.g. 'at least').\n"
    "- Never invent a number that is not in the rows given.\n"
    "- Do not mention SQL, columns, or tables by name unless the question did.\n"
    "\nExamples:\n"
    "  Q: how many employees are active?\n"
    "  Rows: [(53,)]\n"
    "  A: 53 employees are currently active.\n"
    "  Q: who are the top 3 earners in engineering?\n"
    "  Rows: [('Dana Kim', 145000.0), ('Lee Osei', 139500.0), ('Max Ruiz', 138000.0)]\n"
    "  A: The top 3 earners in Engineering are Dana Kim, Lee Osei and Max Ruiz."
)


def _explain_prompt(question: str, sql: str, columns: list[str],
                     rows: list[tuple], truncated: bool) -> str:
    sample = rows[:MAX_EXPLAIN_ROWS]

    def cell(v: object) -> str:
        s = "" if v is None else str(v)
        return s[:MAX_EXPLAIN_CELL_CHARS] + "..." if len(s) > MAX_EXPLAIN_CELL_CHARS else s

    lines = [", ".join(columns)] + [", ".join(cell(v) for v in row) for row in sample]
    note = ""
    if truncated or len(rows) > len(sample):
        note = f"\n\n(showing first {len(sample)} of {len(rows)} rows returned"
        note += ", and the database had more beyond that)" if truncated else ")"
    return (
        f"Question: {question}\n\n"
        f"SQL:\n{sql}\n\n"
        f"Result ({len(rows)} row{'s' if len(rows) != 1 else ''}):\n"
        + "\n".join(lines) + note +
        "\n\nWrite the one-sentence summary."
    )


class LLMClient(Protocol):
    def draft_sql(self, question: str, schema: str, history: str = "") -> SqlDraft: ...
    def repair(self, question: str, schema: str, sql: str, failure: str,
               hints: str = "", attempt: int = 1, history: str = "") -> SqlDraft: ...
    def explain(self, question: str, sql: str, columns: list[str],
                rows: list[tuple], truncated: bool) -> str: ...


class OllamaClient:
    """Local fallback. Free, offline, no rate limits -- and genuinely weaker."""

    def __init__(self, model: str | None = None) -> None:
        import ollama

        self._ollama = ollama
        self.model = model or settings.ollama_model

    def draft_sql(self, question: str, schema: str, history: str = "") -> SqlDraft:
        resp = self._ollama.chat(
            model=self.model,
            messages=[
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": _user_prompt(question, schema, history)},
            ],
            format=SQL_SCHEMA,
            options={"temperature": 0},
        )
        return SqlDraft(**json.loads(resp["message"]["content"]))

    def repair(self, question: str, schema: str, sql: str, failure: str,
               hints: str = "", attempt: int = 1, history: str = "") -> SqlDraft:
        resp = self._ollama.chat(
            model=self.model,
            messages=[
                {"role": "system", "content": REPAIR_SYSTEM},
                {"role": "user",
                 "content": _repair_prompt(question, schema, sql, failure, hints, history)},
            ],
            format=SQL_SCHEMA,
            # Temperature 0 makes a retry byte-identical to the failed attempt.
            # Each repair must explore, or the loop is theatre.
            options={"temperature": min(0.2 * attempt, 0.6)},
        )
        return SqlDraft(**json.loads(resp["message"]["content"]))

    def explain(self, question: str, sql: str, columns: list[str],
                rows: list[tuple], truncated: bool) -> str:
        resp = self._ollama.chat(
            model=self.model,
            messages=[
                {"role": "system", "content": EXPLAIN_SYSTEM},
                {"role": "user",
                 "content": _explain_prompt(question, sql, columns, rows, truncated)},
            ],
            options={"temperature": 0},
        )
        return resp["message"]["content"]


class GeminiClient:
    """Primary. Free AI Studio tier, no credit card."""

    def __init__(self, model: str | None = None) -> None:
        from google import genai

        if not settings.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is not set in .env")
        self._client = genai.Client(api_key=settings.gemini_api_key)
        self.model = model or settings.gemini_model

    def draft_sql(self, question: str, schema: str, history: str = "") -> SqlDraft:
        from google.genai import types

        resp = self._client.models.generate_content(
            model=self.model,
            contents=_user_prompt(question, schema, history),
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM,
                response_mime_type="application/json",
                response_schema=SQL_SCHEMA,
                temperature=0,
            ),
        )
        return SqlDraft(**json.loads(resp.text))

    def repair(self, question: str, schema: str, sql: str, failure: str,
               hints: str = "", attempt: int = 1, history: str = "") -> SqlDraft:
        from google.genai import types

        resp = self._client.models.generate_content(
            model=self.model,
            contents=_repair_prompt(question, schema, sql, failure, hints, history),
            config=types.GenerateContentConfig(
                system_instruction=REPAIR_SYSTEM,
                response_mime_type="application/json",
                response_schema=SQL_SCHEMA,
                temperature=min(0.2 * attempt, 0.6),
            ),
        )
        return SqlDraft(**json.loads(resp.text))

    def explain(self, question: str, sql: str, columns: list[str],
                rows: list[tuple], truncated: bool) -> str:
        from google.genai import types

        resp = self._client.models.generate_content(
            model=self.model,
            contents=_explain_prompt(question, sql, columns, rows, truncated),
            config=types.GenerateContentConfig(
                system_instruction=EXPLAIN_SYSTEM,
                temperature=0,
            ),
        )
        return resp.text


def get_client(provider: str | None = None) -> LLMClient:
    name = (provider or settings.llm_provider).lower()
    if name == "gemini":
        return GeminiClient()
    if name == "ollama":
        return OllamaClient()
    raise ValueError(f"unknown LLM_PROVIDER: {name!r} (expected 'gemini' or 'ollama')")
