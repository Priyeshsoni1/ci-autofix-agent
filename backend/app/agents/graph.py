"""The LangGraph state machine.

    parse_logs -> planner -> investigator -> patcher -> sandbox -> verifier -> human_approval -> create_pr
                                ^                |            |  ^       |              |
                                |                v            v  |(poll) |              v
                                +---------- record_failure <--+--+-------+          finalize
"""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from app.agents.nodes import Services, make_nodes
from app.agents.state import AutoFixState


def _after_parse(state: AutoFixState) -> str:
    return "finalize" if state.get("outcome") == "insufficient_logs" else "planner"


def _after_patcher(state: AutoFixState) -> str:
    return "sandbox" if state.get("patch") else "record_failure"


def _after_sandbox(state: AutoFixState) -> str:
    if state.get("sandbox_job"):
        return "sandbox"  # still running on the remote sandbox: poll again
    tr = state.get("test_result") or {}
    if tr.get("passed") or tr.get("status") == "skipped":
        return "verifier"
    return "record_failure"


def _after_failure(state: AutoFixState) -> str:
    if state.get("outcome") == "no_repo":
        return "finalize"
    return "investigator" if (state.get("attempt") or 1) <= (state.get("max_attempts") or 3) else "finalize"


def _after_verifier(state: AutoFixState) -> str:
    verdict = (state.get("verification") or {}).get("verdict")
    if verdict == "approve":
        return "human_approval"
    if verdict == "reject":
        return "finalize"
    return "record_failure"


def _after_approval(state: AutoFixState) -> str:
    return "create_pr" if (state.get("approval") or {}).get("decision") == "approve" else "finalize"


def build_graph(services: Services, checkpointer=None):
    nodes = make_nodes(services)
    g = StateGraph(AutoFixState)
    for name, fn in nodes.items():
        g.add_node(name, fn)
    g.add_edge(START, "parse_logs")
    g.add_conditional_edges("parse_logs", _after_parse, ["planner", "finalize"])
    g.add_edge("planner", "investigator")
    g.add_edge("investigator", "patcher")
    g.add_conditional_edges("patcher", _after_patcher, ["sandbox", "record_failure"])
    g.add_conditional_edges("sandbox", _after_sandbox, ["sandbox", "verifier", "record_failure"])
    g.add_conditional_edges("record_failure", _after_failure, ["investigator", "finalize"])
    g.add_conditional_edges("verifier", _after_verifier, ["human_approval", "record_failure", "finalize"])
    g.add_conditional_edges("human_approval", _after_approval, ["create_pr", "finalize"])
    g.add_edge("create_pr", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)
