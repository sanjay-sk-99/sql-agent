"""LangGraph wiring.

    START -> retrieve_schema -> draft_sql -> guard -> policy -> execute -> explain_results -> END
                                   ^           |        |          |
                                   |     reject|  breach|     error|/0 rows
                                   |           v        v          v
                                   +-------- repair <----+--- probe_values
                                             (max 2)

    guard  = is this SAFE?     (security, ARCHITECTURE.md section 6)
    policy = is this CORRECT?  (business invariants, section 8)

The loop is bounded by AgentState.attempts, checked in the edge functions.
"""

from __future__ import annotations

from functools import partial

from langgraph.graph import END, START, StateGraph

from sqlagent.agent import nodes
from sqlagent.agent.state import AgentState
from sqlagent.llm import LLMClient, get_client


def build(client: LLMClient) -> "CompiledGraph":  # noqa: F821
    g = StateGraph(AgentState)

    # The LLM is a resource, not state -- injected here, never put on the whiteboard.
    g.add_node("retrieve_schema", nodes.retrieve_schema)
    g.add_node("draft_sql", partial(nodes.draft_sql, client=client))
    g.add_node("guard", nodes.check_guard)
    g.add_node("policy", nodes.check_policy)
    g.add_node("execute", nodes.execute)
    g.add_node("probe_values", nodes.probe_values)
    g.add_node("repair", partial(nodes.repair, client=client))
    g.add_node("give_up", nodes.give_up)
    g.add_node("explain_results", partial(nodes.explain_results, client=client))

    g.add_edge(START, "retrieve_schema")
    g.add_edge("retrieve_schema", "draft_sql")
    g.add_edge("draft_sql", "guard")

    g.add_conditional_edges("guard", nodes.route_after_guard,
                            {"policy": "policy", "repair": "repair", "give_up": "give_up"})
    g.add_conditional_edges("policy", nodes.route_after_policy,
                            {"execute": "execute", "repair": "repair"})
    g.add_conditional_edges("execute", nodes.route_after_execute,
                            {"done": "explain_results", "repair": "repair",
                             "probe_values": "probe_values", "give_up": "give_up"})
    g.add_conditional_edges("probe_values", nodes.route_after_probe,
                            {"repair": "repair", "give_up": "give_up"})

    g.add_edge("repair", "guard")      # a repaired draft is re-validated, always
    g.add_edge("explain_results", END)
    g.add_edge("give_up", END)
    return g.compile()


def ask(question: str, provider: str | None = None, history: str = "") -> AgentState:
    graph = build(get_client(provider))
    return graph.invoke({"question": question, "attempts": 0, "trace": [],
                          "history": history or None})


def astream_ask(question: str, provider: str | None = None, history: str = ""):
    """Like ask(), but yields (mode, payload) pairs as each node completes --
    "updates" is {node_name: <dict that node returned>}, "values" is the full
    merged state so far. Phase 5's API layer forwards "updates" trace entries
    live and keeps the last "values" payload as the final answer."""
    graph = build(get_client(provider))
    return graph.astream(
        {"question": question, "attempts": 0, "trace": [], "history": history or None},
        stream_mode=["updates", "values"],
    )
