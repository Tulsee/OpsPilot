"""Turns ledger evidence into bounded prompts and model output into typed proposals."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from opspilot.agent.llm import Limits, ModelError, Provider
from opspilot.agent.steps import text_digest
from opspilot.knowledge.chunk import estimate_tokens
from opspilot.observability import METRICS
from opspilot.schemas.evidence import EvidenceRecord
from opspilot.schemas.reports import Hypothesis
from opspilot.telemetry.repository import Signal
from opspilot.tools.config import AgentConfig
from opspilot.tools.scope import InvestigationScope
from opspilot.verification.facts import describe
from opspilot.verification.policy import EvidencePolicy

log = logging.getLogger(__name__)
PROMPTS = Path(__file__).parent / "prompts"
PLAN_TOKENS, HYPOTHESIS_TOKENS = 384, 768
EXCERPT_CHARS = 400

FollowUp = Literal[
    "get_metric_summary", "compare_signals", "get_metric_series", "get_log_summary",
    "get_trace_summary", "get_recent_changes", "get_data_quality", "get_dependencies",
]  # fmt: skip
TOOL_HELP = {
    "compare_signals": "all metrics of one service against the reference window",
    "get_metric_summary": "one metric of one service (needs metric)",
    "get_metric_series": "one metric over time (needs metric)",
    "get_log_summary": "warning and error log codes of one service",
    "get_trace_summary": "slowest traces through one service and the stage that grew",
    "get_recent_changes": "deployments of one service near the onset",
    "get_data_quality": "missing or stale metric streams of one service",
    "get_dependencies": "declared neighbours of one service",
}


class _Loose(BaseModel):
    model_config = ConfigDict(extra="ignore")


class PlannedCall(_Loose):
    tool: FollowUp
    service: Annotated[str, StringConstraints(max_length=64)]
    metric: Signal | None = None
    purpose: Annotated[str, StringConstraints(max_length=200)] = ""


class PlanOutput(_Loose):
    calls: list[PlannedCall] = Field(max_length=3)
    stop: bool = False


class ProposedHypothesis(_Loose):
    cause_id: Annotated[str, StringConstraints(max_length=64)]
    affected_component: Annotated[str, StringConstraints(max_length=64)]
    supporting_evidence_ids: list[str] = Field(max_length=8)
    counterevidence_ids: list[str] = Field(default_factory=list, max_length=6)
    guidance_ids: list[str] = Field(default_factory=list, max_length=4)
    missing_information: list[Annotated[str, StringConstraints(max_length=200)]] = Field(
        default_factory=list, max_length=4
    )
    reasoning_summary: Annotated[str, StringConstraints(max_length=600)] = ""


class HypothesisOutput(_Loose):
    hypotheses: list[ProposedHypothesis] = Field(max_length=4)


def _clean(text: str) -> str:
    """Neutralise characters that could imitate prompt structure."""
    return " ".join(text.replace("<", "(").replace(">", ")").split())


class ModelAgent:
    def __init__(
        self,
        provider: Provider,
        cfg: AgentConfig,
        policy: EvidencePolicy,
        spend: Callable[[str], bool],
        remaining: Callable[[str], float],
        context_tokens: int,
        timeout: float,
    ) -> None:
        self.provider, self.cfg, self.policy = provider, cfg, policy
        self.spend, self.remaining = spend, remaining
        self.context_tokens, self.timeout = context_tokens, timeout
        self.name = provider.name
        self.plan_prompt = (PROMPTS / "plan_v1.md").read_text(encoding="utf-8")
        self.hypothesis_prompt = (PROMPTS / f"{cfg.prompt_version}.md").read_text(encoding="utf-8")
        self.prompt_digest = text_digest(self.plan_prompt + self.hypothesis_prompt)

    # -- public contract used by InvestigationSteps -------------------------

    def plan(
        self, scope: InvestigationScope, evidence: Sequence[EvidenceRecord], round_: int,
        warnings: list[str],
    ) -> tuple[list[dict[str, Any]] | None, bool]:  # fmt: skip
        done = sorted({f"{e.tool}({e.service or ''})" for e in evidence if e.kind != "document"})
        tools = "\n".join(f"- {k}: {v}" for k, v in TOOL_HELP.items())
        head = f"Tools:\n{tools}\nServices: {', '.join(scope.services)}\nAlready done: {', '.join(done)}"
        schema = PlanOutput.model_json_schema()
        schema["$defs"]["PlannedCall"]["properties"]["service"]["enum"] = scope.services
        observed = [e for e in evidence if e.kind != "document"]
        user = self._context(scope, observed, head, PLAN_TOKENS, self.plan_prompt, schema, warnings)
        out = self._structured(
            scope, self.plan_prompt, user, schema, PlanOutput, PLAN_TOKENS, warnings
        )
        if out is None:
            return None, False
        calls = []
        for c in out.calls:
            args: dict[str, Any] = {"service": c.service}
            if c.tool in ("get_metric_summary", "get_metric_series"):
                if c.metric is None:
                    continue  # rejected, never silently replaced by another metric
                args["metric"] = c.metric.value
            elif c.tool == "compare_signals":
                args["metrics"] = [x.value for x in self.cfg.signals]
            calls.append({"tool": c.tool, "arguments": args, "purpose": _clean(c.purpose)})
        return calls, out.stop

    def hypothesize(
        self, scope: InvestigationScope, evidence: Sequence[EvidenceRecord], warnings: list[str]
    ) -> list[Hypothesis] | None:
        causes = "\n".join(f"- {k}: {v.description}" for k, v in self.policy.causes.items())
        schema = HypothesisOutput.model_json_schema()
        props = schema["$defs"]["ProposedHypothesis"]["properties"]
        props["cause_id"]["enum"] = list(self.policy.causes)
        props["affected_component"]["enum"] = scope.services
        user = self._context(
            scope, evidence, f"Candidate causes:\n{causes}", HYPOTHESIS_TOKENS,
            self.hypothesis_prompt, schema, warnings,
        )  # fmt: skip
        out = self._structured(
            scope,
            self.hypothesis_prompt,
            user,
            schema,
            HypothesisOutput,
            HYPOTHESIS_TOKENS,
            warnings,
        )
        if out is None:
            return None
        result = []
        for h in out.hypotheses[: self.cfg.max_hypotheses]:
            known = self.policy.causes.get(h.cause_id)
            result.append(
                Hypothesis(
                    **{
                        **h.model_dump(),
                        "supporting_evidence_ids": [x[:16] for x in h.supporting_evidence_ids],
                        "counterevidence_ids": [x[:16] for x in h.counterevidence_ids],
                        "guidance_ids": [x[:16] for x in h.guidance_ids],
                        "next_check_ids": known.next_checks if known else [],
                    }
                )
            )
        return result

    # -- internals ----------------------------------------------------------

    def _context(
        self, scope: InvestigationScope, evidence: Sequence[EvidenceRecord], head: str,
        output_tokens: int, system: str, schema: dict[str, Any], warnings: list[str],
    ) -> str:  # fmt: skip
        """Mandatory scope first, abnormal observations next, guidance last."""
        intro = (
            f"Incident scope: services {', '.join(scope.affected)} affected; investigate {scope.primary}.\n"
            f"Window {scope.window_start:%H:%M:%S}-{scope.window_end:%H:%M:%S} UTC.\n{head}\n"
        )
        budget = self.context_tokens - output_tokens - 200
        budget -= (
            estimate_tokens(system) + estimate_tokens(intro) + estimate_tokens(str(schema)) // 3
        )

        def priority(e: EvidenceRecord) -> int:
            if e.kind == "document":
                return 3
            if e.kind == "metric_comparison":
                state = e.facts["state"]
                return 0 if state == "abnormal" else 4 if state == "not_applicable" else 2
            return 1

        lines, omitted = [], 0
        for e in sorted(evidence, key=priority):
            text = _clean(describe(e))
            if e.kind == "document":
                text += f": {_clean(e.facts['excerpt'])[:EXCERPT_CHARS]}"
            line = f"[{e.evidence_id}] {text}"
            cost = estimate_tokens(line)
            if cost > budget:
                omitted += 1
                continue
            budget -= cost
            lines.append(line)
        if omitted:
            note = f"{omitted} evidence records were omitted from a model prompt to fit its context"
            if note not in warnings:
                warnings.append(note)
        return f"{intro}<evidence>\n" + "\n".join(lines) + "\n</evidence>"

    def _structured[T: BaseModel](
        self, scope: InvestigationScope, system: str, user: str, schema: dict[str, Any],
        output: type[T], output_tokens: int, warnings: list[str],
    ) -> T | None:  # fmt: skip
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        reason = "invalid_model_output"
        for _ in range(2):  # first attempt plus one repair
            left = self.remaining(scope.investigation_id)
            if left <= 1:
                reason = "deadline"
                break
            if not self.spend(scope.investigation_id):
                reason = "model_call_budget"
                break
            limits = Limits(self.context_tokens, output_tokens, min(self.timeout, left))
            try:
                with METRICS.model_seconds.time():
                    raw = self.provider.generate(messages, schema, limits)
                for kind, n in self.provider.last_usage.items():
                    METRICS.model_tokens.labels(kind.removesuffix("_tokens")).inc(n)
            except ModelError as exc:
                reason = str(exc)
                break
            try:
                return output.model_validate_json(raw)
            except ValidationError as exc:
                METRICS.model_parse_failures.inc()
                fields = sorted({".".join(map(str, e["loc"])) or "document" for e in exc.errors()})[
                    :5
                ]
                messages = [
                    *messages[:2],
                    {"role": "user", "content": f"The previous reply was invalid at: {', '.join(fields)}. Reply again with valid JSON only."},
                ]  # fmt: skip
        if reason in ("deadline", "model_call_budget"):
            METRICS.budget_exhausted.labels("time" if reason == "deadline" else "model").inc()
        log.warning("model step fell back: %s", reason)
        text = f"Model step used the deterministic fallback ({reason})"
        if text not in warnings:
            warnings.append(text)
        return None
