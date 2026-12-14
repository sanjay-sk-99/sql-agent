#!/usr/bin/env python
"""Phase 1 CLI.  Usage:  uv run ask.py "top 5 highest paid engineers" """

from __future__ import annotations

import argparse
import sys

from sqlagent.baseline import Answer, ask as baseline_ask
from sqlagent.config import settings

DIM, BOLD, RED, GREEN, YELLOW, RESET = (
    "\033[2m", "\033[1m", "\033[31m", "\033[32m", "\033[33m", "\033[0m",
)


def _table(columns: list[str], rows: list[tuple]) -> str:
    if not columns:
        return "(no columns)"
    cells = [[("" if v is None else str(v)) for v in r] for r in rows]
    widths = [
        max(len(c), *(len(row[i]) for row in cells)) if cells else len(c)
        for i, c in enumerate(columns)
    ]
    out = ["  ".join(c.ljust(widths[i]) for i, c in enumerate(columns)),
           "  ".join("-" * w for w in widths)]
    out += ["  ".join(row[i].ljust(widths[i]) for i in range(len(columns))) for row in cells]
    return "\n".join(out)


def render(a: Answer) -> int:
    if a.failure:
        print(f"{RED}✗ {a.failure}{RESET}")
        return 2

    print(f"\n{BOLD}SQL{RESET}")
    for line in (a.draft.sql if a.draft else "").splitlines():
        print(f"  {line}")
    if a.draft and a.draft.reasoning:
        print(f"\n{DIM}  model's reasoning: {a.draft.reasoning}{RESET}")

    g = a.guard
    if g and not g.ok:
        print(f"\n{BOLD}Guard{RESET}  {RED}✗ rejected{RESET} — {g.reason}")
        print(f"{DIM}  (Phase 2 will feed this reason back and retry. Phase 1 stops here.){RESET}")
        return 1
    print(f"\n{BOLD}Guard{RESET}  {GREEN}✓ passed{RESET}"
          f"{DIM}  tables: {', '.join(sorted(g.tables)) or 'none'}{RESET}")

    r = a.result
    if r is None:
        return 1
    if not r.ok:
        print(f"\n{BOLD}Result{RESET} {RED}✗ {r.error}{RESET}")
        return 1

    print(f"\n{BOLD}Rows{RESET}   {len(r.rows)}"
          f"{'  (truncated)' if r.truncated else ''}\n")
    if r.rows:
        print(_table(r.columns, r.rows))
    else:
        print(f"{YELLOW}  (no results){RESET}")
        print(f"{DIM}  Zero rows is not an error — and that is the problem.\n"
              f"  Nothing errored, so nothing tells you the answer is wrong.{RESET}")
    return 0


def render_agent(state) -> int:
    print(f"\n{BOLD}Agent trace{RESET}")
    for ev in state.get("trace", []):
        detail = " ".join(ev["detail"].split())
        colour = RED if ("VIOLATION" in detail or "REJECTED" in detail) else DIM
        print(f"  {ev['step']:16} {colour}{detail[:110]}{RESET}")

    explanation = state.get("explanation")
    if explanation:
        print(f"\n{BOLD}Answer{RESET}  {explanation}")

    print(f"\n{BOLD}SQL{RESET}")
    for line in (state.get("sql") or "").splitlines():
        print(f"  {line}")

    r = state.get("result")
    note = state.get("answer_note")
    if note:
        print(f"\n{YELLOW}  {note}{RESET}")
    if r is None or not r.ok:
        print(f"\n{BOLD}Result{RESET} {RED}{(r.error if r else 'no result')}{RESET}")
        return 1
    print(f"\n{BOLD}Rows{RESET}   {len(r.rows)}"
          f"  {DIM}(repairs: {state.get('attempts', 0)}){RESET}\n")
    print(_table(r.columns, r.rows) if r.rows else f"{YELLOW}  (no results){RESET}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Natural-language to SQL")
    p.add_argument("question", nargs="+")
    p.add_argument("--provider", choices=["ollama", "gemini"], default=None)
    p.add_argument("--baseline", action="store_true",
                   help="use the Phase 1 naive pipeline instead of the agent")
    args = p.parse_args()

    question = " ".join(args.question)
    provider = args.provider or settings.llm_provider
    mode = "baseline" if args.baseline else "agent"
    print(f"{DIM}{mode} | provider: {provider} | {question}{RESET}")

    if args.baseline:
        return render(baseline_ask(question, provider))
    from sqlagent.agent.graph import ask as agent_ask
    return render_agent(agent_ask(question, provider))


if __name__ == "__main__":
    sys.exit(main())
