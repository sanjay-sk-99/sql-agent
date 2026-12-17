"""Load the hand-written semantic layer and format it for the prompt.

Canonical SQL fragments come FIRST: a small model copies a fragment reliably
but drops a prose rule when several apply at once.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

import yaml

MODEL_PATH = Path(__file__).resolve().parent.parent / "semantics" / "model.yaml"


@cache
def _load() -> dict:
    return yaml.safe_load(MODEL_PATH.read_text()) or {}


def as_prompt(tables: list[str] | None = None) -> str:
    model = _load()
    out: list[str] = []

    if patterns := model.get("patterns"):
        out.append("CANONICAL SQL FRAGMENTS -- copy these verbatim when they apply:")
        out += [f"  {name}: {str(frag).strip()}" for name, frag in patterns.items()]

    if rules := model.get("rules"):
        out.append("\nBUSINESS RULES -- these override anything column names suggest:")
        out += [f"  {i}. {r}" for i, r in enumerate(rules, 1)]

    if joins := model.get("joins"):
        out.append("\nJOIN KEYS:")
        out += [f"  {j}" for j in joins]

    return "\n".join(out)
