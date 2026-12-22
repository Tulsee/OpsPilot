from __future__ import annotations

from typing import Any, TypedDict


class InvestigationState(TypedDict, total=False):
    """Small, JSON-serialisable checkpoint. Evidence stays in the ledger."""

    investigation_id: str
    scope: dict[str, Any]
    pending_tool_calls: list[dict[str, Any]]
    rounds: int
    planner_stopped: bool
    hypotheses: list[dict[str, Any]]
    hypothesis_origin: str
    verification: dict[str, Any]
    disposition: str
    draft_report_id: str
    review: dict[str, Any]
    warnings: list[str]
