"""Investigation steps. Each is idempotent, so a replayed graph node repeats no side effect."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from opspilot.agent.state import InvestigationState
from opspilot.catalog import Catalog
from opspilot.investigation import add_event, add_investigation
from opspilot.jobs.queue import JobQueue
from opspilot.knowledge.index import KnowledgeIndex
from opspilot.observability import METRICS
from opspilot.reports.build import build_payload
from opspilot.schemas.evidence import EvidenceRecord
from opspilot.schemas.reports import Hypothesis, Verification
from opspilot.storage import models as m
from opspilot.storage.db import now_us, session_scope
from opspilot.telemetry.repository import TelemetryRepository
from opspilot.timeutil import from_us, parse_iso
from opspilot.tools.config import AgentConfig
from opspilot.tools.ledger import EvidenceLedger
from opspilot.tools.registry import BudgetExceeded, ToolRegistry
from opspilot.tools.scope import InvestigationScope, build_scope
from opspilot.verification.policy import EvidencePolicy, assess
from opspilot.verification.verifier import Verifier


class Cancelled(RuntimeError):
    pass


class DeadlineExceeded(RuntimeError):
    pass


class InvestigationSteps:
    def __init__(
        self,
        engine: Engine,
        catalog: Catalog,
        index: KnowledgeIndex | None,
        cfg: AgentConfig,
        policy: EvidencePolicy,
        model: Any,
        max_tool_calls: int = 12,
        max_rounds: int = 2,
        deadline_seconds: float = 180,
        use_retrieval: bool = True,
        max_model_calls: int = 5,
    ) -> None:
        self.engine, self.catalog, self.cfg, self.policy = engine, catalog, cfg, policy
        self.model = model  # None selects the deterministic playbook
        self.registry = ToolRegistry(
            engine, TelemetryRepository(engine), catalog, index, cfg, max_tool_calls
        )
        self.verifier = Verifier(policy)
        self._running: dict[str, float] = {}  # start time of the step in progress
        self.max_rounds, self.deadline_seconds = max_rounds, deadline_seconds
        self.use_retrieval, self.max_model_calls = use_retrieval, max_model_calls

    # -- durable bookkeeping ------------------------------------------------

    def timed(
        self, stage: str, message: str, fn: Callable[[InvestigationState], InvestigationState]
    ) -> Callable[[InvestigationState], InvestigationState]:
        """Wrap a step with cancellation, compute-deadline and progress records."""

        def run(state: InvestigationState) -> InvestigationState:
            inv_id = state["investigation_id"]
            with session_scope(self.engine) as s:
                inv = s.get_one(m.Investigation, inv_id)
                if inv.cancel_requested:
                    raise Cancelled(inv_id)
                inv.stage = stage
                add_event(s, inv_id, stage, message)
            started = time.perf_counter()
            self._running[inv_id] = started
            try:
                return fn(state)
            finally:
                self._running.pop(inv_id, None)
                METRICS.steps.labels(stage).observe(time.perf_counter() - started)
                with session_scope(self.engine) as s:
                    inv = s.get_one(m.Investigation, inv_id)
                    inv.compute_ms += int((time.perf_counter() - started) * 1000)

        return run

    def remaining_seconds(self, investigation_id: str) -> float:
        """Budget left. Stored durably, so a restart cannot reset it."""
        with session_scope(self.engine) as s:
            used = s.get_one(m.Investigation, investigation_id).compute_ms
        started = self._running.get(investigation_id)
        current = time.perf_counter() - started if started is not None else 0.0
        return self.deadline_seconds - used / 1000 - current

    def _scope(self, state: InvestigationState) -> InvestigationScope:
        return InvestigationScope.model_validate(state["scope"])

    def _uses_model(self, state: InvestigationState) -> bool:
        if self.model is None:
            return False
        with session_scope(self.engine) as s:
            return s.get_one(m.Investigation, state["investigation_id"]).mode == "agentic"

    def spend_model_call(self, investigation_id: str) -> bool:
        """Reserve one model call before it is made; failed calls and repairs count too."""
        with session_scope(self.engine) as s:
            inv = s.get_one(m.Investigation, investigation_id)
            if inv.llm_calls_used >= self.max_model_calls:
                return False
            inv.llm_calls_used += 1
            return True

    def _evidence(self, state: InvestigationState) -> list[EvidenceRecord]:
        return EvidenceLedger(self.engine, state["investigation_id"]).all()

    def _call(self, state: InvestigationState, tool: str, args: dict[str, Any], why: str) -> bool:
        """Execute one call and record a warning instead of failing the investigation."""
        warnings = state.setdefault("warnings", [])
        if self.remaining_seconds(state["investigation_id"]) <= 0:
            _warn(warnings, "Compute deadline reached; remaining observations were not collected")
            return False
        try:
            r = self.registry.execute(self._scope(state), tool, args, why)
        except BudgetExceeded:
            _warn(warnings, "Tool call budget exhausted; later observations were not collected")
            return False
        if r.status == "rejected":
            _warn(warnings, f"A requested {tool} call was rejected ({r.error})")
        elif r.status != "ok":
            what = "Operational guidance" if tool == "retrieve_runbooks" else f"Source for {tool}"
            _warn(warnings, f"{what} unavailable ({r.error})")
        return r.status == "ok" and not r.cached

    # -- steps --------------------------------------------------------------

    def start(self, state: InvestigationState) -> InvestigationState:
        inv_id = state["investigation_id"]
        scope = build_scope(self.engine, self.catalog, inv_id, self.cfg)
        with session_scope(self.engine) as s:
            s.get_one(m.Investigation, inv_id).scope = scope.model_dump(mode="json")
        return {
            "investigation_id": inv_id, "scope": scope.model_dump(mode="json"), "rounds": 0,
            "warnings": [], "pending_tool_calls": [], "planner_stopped": False,
        }  # fmt: skip

    def collect(self, state: InvestigationState) -> InvestigationState:
        primary = self._scope(state).primary
        self._call(state, "get_incident_summary", {}, "Alerts visible at the cutoff")
        self._call(state, "get_data_quality", {"service": primary}, "Coverage and freshness")
        metrics = [x.value for x in self.cfg.signals]
        self._call(
            state,
            "compare_signals",
            {"service": primary, "metrics": metrics},
            "Compare with reference window",
        )
        self._call(state, "get_log_summary", {"service": primary}, "Warning and error templates")
        return {"warnings": state["warnings"]}

    def retrieve(self, state: InvestigationState) -> InvestigationState:
        if self.use_retrieval:
            query = symptom_query(self._scope(state), self._evidence(state))
            self._call(
                state, "retrieve_runbooks", {"query": query}, "Guidance for observed symptoms"
            )
        return {"warnings": state["warnings"]}

    def playbook_calls(self, scope: InvestigationScope, round_: int) -> list[dict[str, Any]]:
        p = scope.primary
        near = [*self.catalog.dependencies(p), *self.catalog.dependents(p)]
        near = [x for x in near if x in scope.services]
        rounds: list[list[tuple[str, dict[str, Any], str]]] = [
            [
                ("get_trace_summary", {"service": p}, "Find the dominant stage"),
                ("get_recent_changes", {"service": p}, "Look for a change near the onset"),
            ],
            [],
        ]
        if near:
            metrics = [x.value for x in self.cfg.signals]
            rounds[0].append(("compare_signals", {"service": near[0], "metrics": metrics}, "Compare the neighbouring service"))  # fmt: skip
            rounds[1].append(("get_log_summary", {"service": near[0]}, "Errors at the neighbour"))
        chosen = rounds[round_] if round_ < len(rounds) else []
        return [{"tool": t, "arguments": a, "purpose": w} for t, a, w in chosen]

    def plan(self, state: InvestigationState) -> InvestigationState:
        scope, round_ = self._scope(state), state["rounds"]
        calls: list[dict[str, Any]] | None = None
        stopped = False
        if self._uses_model(state):
            calls, stopped = self.model.plan(
                scope, self._evidence(state), round_, state["warnings"]
            )
        if calls is None:
            calls = self.playbook_calls(scope, round_)
        return {
            "pending_tool_calls": calls[: self.cfg.followups_per_round],
            "planner_stopped": stopped, "warnings": state["warnings"],
        }  # fmt: skip

    def execute(self, state: InvestigationState) -> InvestigationState:
        new = 0
        for c in state["pending_tool_calls"]:
            new += self._call(state, c["tool"], c["arguments"], c.get("purpose", ""))
        return {
            "pending_tool_calls": [], "rounds": state["rounds"] + 1,
            "planner_stopped": state.get("planner_stopped", False) or new == 0,
            "warnings": state["warnings"],
        }  # fmt: skip

    def complete(self, state: InvestigationState) -> InvestigationState:
        """Run the standard checks a planner left out, unless some cause is already supported."""
        if self._uses_model(state):
            scope = self._scope(state)
            verdicts = assess(self.policy, self._evidence(state), scope.services)
            if not any(v.verdict == "supported" for v in verdicts.values()):
                for round_ in range(2):
                    for c in self.playbook_calls(scope, round_):
                        if self.registry.calls_used(scope) < self.registry.max_calls:
                            why = f"{c['purpose']} (standard check the planner left open)"
                            self._call(state, c["tool"], c["arguments"], why)
        return {"warnings": state["warnings"]}

    def hypothesize(self, state: InvestigationState) -> InvestigationState:
        scope, evidence = self._scope(state), self._evidence(state)
        proposed: list[Hypothesis] | None = None
        if self._uses_model(state):
            proposed = self.model.hypothesize(scope, evidence, state["warnings"])
        origin = "model"
        if proposed is None:
            proposed, origin = self.verifier.propose(scope, evidence), "playbook"
        return {
            "hypotheses": [h.model_dump() for h in proposed], "hypothesis_origin": origin,
            "warnings": state["warnings"],
        }  # fmt: skip

    def verify(self, state: InvestigationState) -> InvestigationState:
        result = self.verifier.verify(
            self._scope(state), [Hypothesis.model_validate(h) for h in state["hypotheses"]],
            self._evidence(state), state["hypothesis_origin"],
        )  # fmt: skip
        for f in result.findings:
            for issue in f.issues:
                METRICS.evidence_issues.labels(issue.split(":")[0]).inc()
        return {"verification": result.model_dump(), "disposition": result.disposition}

    def wants_more(self, state: InvestigationState) -> bool:
        """Routing uses counters and budgets, never model-provided text."""
        inv_id = state["investigation_id"]
        return (
            state["rounds"] < self.max_rounds
            and not state.get("planner_stopped")
            and self.registry.calls_used(self._scope(state)) < self.registry.max_calls
            and self.remaining_seconds(inv_id) > 0
        )

    def draft(self, state: InvestigationState) -> InvestigationState:
        inv_id, scope = state["investigation_id"], self._scope(state)
        report_id = f"rep-{inv_id.removeprefix('inv-')}-v1"
        evidence = self._evidence(state)
        with session_scope(self.engine) as s:
            inv = s.get_one(m.Investigation, inv_id)
            inv.tool_calls_used = self.registry.calls_used(scope)
            if s.get(m.Report, report_id) is None:
                payload = build_payload(
                    s.get_one(m.Incident, scope.incident_id), inv, scope, evidence,
                    Verification.model_validate(state["verification"]), self.policy,
                    state["warnings"], self.cfg.overview_signals,
                    {
                        "agent_config": self.cfg.version,
                        "model": self.model.name if inv.llm_calls_used else None,
                        "prompt_sha256": self.model.prompt_digest if inv.llm_calls_used else None,
                        "hypotheses_from": state["hypothesis_origin"],
                        "tool_calls": inv.tool_calls_used,
                        "model_calls": inv.llm_calls_used,
                        "compute_ms": inv.compute_ms,
                    },
                )  # fmt: skip
                s.add(
                    m.Report(
                        report_id=report_id, investigation_id=inv_id, revision=1,
                        disposition=state["disposition"], status="draft", origin="system",
                        payload=payload, created_us=now_us(),
                    )
                )  # fmt: skip
            inv.disposition, inv.warnings = state["disposition"], list(state["warnings"])
        return {"draft_report_id": report_id}

    def finalize(self, state: InvestigationState) -> InvestigationState:
        """Apply a stored review. Safe to repeat after a crash."""
        review, inv_id = state["review"], state["investigation_id"]
        with session_scope(self.engine) as s:
            original = s.get_one(m.Report, review["report_id"])
            decision = review["decision"]
            if decision == "approve":
                original.status = "approved"
            elif decision == "edit":
                original.status = "superseded"
                s.get_one(m.Report, review["final_report_id"]).status = "approved"
            elif decision == "reject":
                original.status = "rejected"
            else:
                original.status = "superseded"
                self._follow_up(s, inv_id, review)
        return {"disposition": state["disposition"]}

    def _follow_up(self, s: Session, inv_id: str, review: dict[str, Any]) -> None:
        """A new bounded run with its own budget; the first assessment is preserved."""
        if s.scalar(select(m.Investigation).where(m.Investigation.parent_id == inv_id)):
            return
        parent = s.get_one(m.Investigation, inv_id)
        as_of = parse_iso(review["as_of"]) if review["as_of"] else from_us(parent.as_of_us)
        child = add_investigation(
            s, parent.incident_id, as_of, parent.mode, self.cfg, review["reviewer"], inv_id
        )
        JobQueue(self.engine, self.cfg).enqueue(
            s, "investigate", f"follow-up:{review['review_id']}", review, child
        )

    # -- deterministic orchestration ----------------------------------------

    def run_inline(self, investigation_id: str) -> InvestigationState:
        """The same steps as the graph, in process and without checkpoints (benchmarks, tests)."""
        state: InvestigationState = {"investigation_id": investigation_id}
        for step in (self.start, self.collect, self.retrieve):
            state.update(step(state))
        while True:
            state.update(self.plan(state))
            if not state["pending_tool_calls"]:
                break
            state.update(self.execute(state))
            if not self.wants_more(state):
                break
        for step in (self.complete, self.hypothesize, self.verify, self.draft):
            state.update(step(state))
        return state


def _warn(warnings: list[str], text: str) -> None:
    if text not in warnings:
        warnings.append(text)


def symptom_query(scope: InvestigationScope, evidence: list[EvidenceRecord]) -> str:
    """Retrieval query built only from observed facts."""
    words = {
        "http_p95_latency": "elevated p95 latency",
        "http_error_rate": "elevated 5xx error rate",
        "http_request_rate": "request rate above normal",
        "db_pool_wait_p95": "connection pool wait",
        "db_query_p95": "slow storage statement duration",
        "queue_delay_p95": "queue delay",
        "dependency_p95_latency": "slow dependency call",
        "dependency_error_rate": "dependency errors",
    }
    parts = [scope.primary]
    for e in evidence:
        if e.kind == "metric_comparison" and e.facts["state"] == "abnormal":
            parts.append(words.get(e.facts["metric"], e.facts["metric"].replace("_", " ")))
        elif e.kind == "log_templates":
            parts += [t["template"] for t in e.facts["templates"][:3] if t["count"] >= 3]
        elif e.kind == "data_quality" and e.facts["stopped_streams"]:
            parts.append("missing stale metrics")
    return "; ".join(dict.fromkeys(parts))[:500]


def text_digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()
