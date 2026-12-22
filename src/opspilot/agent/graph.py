"""LangGraph orchestration with explicit edges, a durable checkpoint and a review interrupt."""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from opspilot.agent.state import InvestigationState
from opspilot.agent.steps import InvestigationSteps

RECURSION_LIMIT = 40  # secondary guard; the budgets in InvestigationSteps come first


def build_graph(steps: InvestigationSteps, checkpointer: Any) -> Any:
    def review(state: InvestigationState) -> InvestigationState:
        # The draft was stored by the previous node, so re-running this node has no side effect.
        return {"review": interrupt({"draft_report_id": state["draft_report_id"]})}

    def route_plan(state: InvestigationState) -> str:
        return "execute" if state["pending_tool_calls"] else "complete"

    def route_execution(state: InvestigationState) -> str:
        return "plan" if steps.wants_more(state) else "complete"

    def plan(state: InvestigationState) -> InvestigationState:
        out = steps.plan(state)
        if not out["pending_tool_calls"]:
            out["planner_stopped"] = True
        return out

    g: Any = StateGraph(InvestigationState)
    nodes: list[tuple[str, str, Any]] = [
        ("start", "Scope and budgets validated", steps.start),
        ("collect", "Collecting initial observations", steps.collect),
        ("retrieve", "Retrieving applicable runbooks", steps.retrieve),
        ("plan", "Choosing follow-up checks", plan),
        ("execute", "Running read-only tools", steps.execute),
        ("complete", "Checking for skipped observations", steps.complete),
        ("hypothesize", "Comparing candidate causes", steps.hypothesize),
        ("verify", "Verifying citations and coverage", steps.verify),
        ("draft", "Saving the draft report", steps.draft),
    ]
    for name, message, fn in nodes:
        g.add_node(name, steps.timed(name, message, fn))
    g.add_node("review", review)
    g.add_node("finalize", steps.finalize)
    g.add_edge(START, "start")
    g.add_edge("start", "collect")
    g.add_edge("collect", "retrieve")
    g.add_edge("retrieve", "plan")
    g.add_conditional_edges("plan", route_plan, {"execute": "execute", "complete": "complete"})
    g.add_conditional_edges("execute", route_execution, {"plan": "plan", "complete": "complete"})
    g.add_edge("complete", "hypothesize")
    g.add_edge("hypothesize", "verify")
    g.add_edge("verify", "draft")
    g.add_edge("draft", "review")
    g.add_edge("review", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)
