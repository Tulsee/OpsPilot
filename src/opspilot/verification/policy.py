"""Cause-specific evidence patterns and their evaluation against a ledger."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import model_validator

from opspilot.schemas.common import StrictModel
from opspilot.schemas.evidence import EvidenceRecord
from opspilot.telemetry.repository import Signal

SELF = "$self"
CASCADE_TEMPLATES = {"DEPENDENCY_ERROR", "UPSTREAM_ERROR"}
MIN_LOG_COUNT = 3


class Pattern(StrictModel):
    metric: Signal | None = None
    service: str | None = None
    state: Literal["abnormal", "normal", "no_data"] | None = None
    log: str | None = None
    trace: str | None = None
    change_within_seconds: int | None = None
    stopped_stream: str | None = None
    novel_error: bool | None = None

    @model_validator(mode="after")
    def _one_kind(self) -> Pattern:
        kinds = [self.metric, self.log, self.trace, self.change_within_seconds,
                 self.stopped_stream, self.novel_error]  # fmt: skip
        if sum(k is not None for k in kinds) != 1:
            raise ValueError("a pattern must test exactly one kind of observation")
        return self

    def bind(self, service: str) -> Pattern:
        return self.model_copy(update={"service": service}) if self.service == SELF else self

    @property
    def signal(self) -> str:
        """Identity used to decide whether two observations are independent."""
        if self.metric:
            return f"metric:{self.service}:{self.metric.value}"
        for kind in ("log", "trace", "stopped_stream"):
            if getattr(self, kind):
                return f"{kind}:{self.service}"
        return f"log:{self.service}" if self.novel_error else f"change:{self.service}"

    def describe(self) -> str:
        if self.metric:
            return f"{self.metric.value} for {self.service}"
        if self.log or self.novel_error:
            return f"{self.log or 'new error'} logs for {self.service}"
        if self.trace:
            return f"trace timing for {self.trace}"
        return f"{self.stopped_stream or 'change events'} for {self.service}"


class CausePolicy(StrictModel):
    description: str
    component: str
    primary: list[Pattern]
    corroborating: list[Pattern]
    contrary: list[Pattern] = []
    excluded_by: list[Pattern] = []
    explained_by: list[str] = []
    distinguishing: list[Pattern] = []
    direct: list[Pattern] = []
    next_checks: list[str]


class EvidencePolicy(StrictModel):
    version: str
    next_checks: dict[str, str]
    causes: dict[str, CausePolicy]
    core_signals: list[Signal] = [Signal.LATENCY_P95, Signal.ERROR_RATE]

    @model_validator(mode="after")
    def _references(self) -> EvidencePolicy:
        for name, c in self.causes.items():
            if bad := set(c.next_checks) - set(self.next_checks):
                raise ValueError(f"{name}: unknown next checks {sorted(bad)}")
            if bad := set(c.explained_by) - set(self.causes):
                raise ValueError(f"{name}: unknown causes {sorted(bad)}")
        return self


@lru_cache(maxsize=4)
def load_policy(path: str | Path) -> EvidencePolicy:
    return EvidencePolicy.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


@dataclass
class Match:
    pattern: Pattern
    ids: list[str]
    observed: bool

    def __bool__(self) -> bool:
        return bool(self.ids)


@dataclass
class Assessment:
    cause_id: str
    component: str
    verdict: str
    strength: str
    support: list[str] = field(default_factory=list)
    counter: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


_RANK = {"supported": 5, "conflicting": 4, "plausible": 3, "undetermined": 2, "unsupported": 1}
_STRENGTH = {"strong": 3, "moderate": 2, "weak": 1, "none": 0}


def _log_hit(p: Pattern, e: EvidenceRecord) -> bool:
    window = max(1, e.facts.get("window_seconds", 1))
    base_window = max(1, e.facts.get("baseline_seconds", 1))
    for t in e.facts["templates"]:
        if p.novel_error:
            if t["severity"] == "INFO" or t["template"] in CASCADE_TEMPLATES or not t["novel"]:
                continue
        elif t["template"] != p.log:
            continue
        elevated = t["count"] / window > 3 * t["baseline_count"] / base_window
        if t["count"] >= MIN_LOG_COUNT and elevated:
            return True
    return False


def match(p: Pattern, evidence: Sequence[EvidenceRecord]) -> Match:
    ids, observed = [], False
    for e in evidence:
        f = e.facts
        if p.trace is not None:
            if e.kind == "trace_summary" and e.status != "no_data":
                observed = True
                if f.get("dominant_operation") == p.trace:
                    ids.append(e.evidence_id)
            continue
        if e.service != p.service:
            continue
        if p.metric and e.kind == "metric_comparison" and f["metric"] == p.metric.value:
            observed = observed or f["state"] in ("normal", "abnormal")
            if f["state"] == p.state:
                ids.append(e.evidence_id)
        elif (p.log or p.novel_error) and e.kind == "log_templates" and e.status != "no_data":
            observed = True
            if _log_hit(p, e):
                ids.append(e.evidence_id)
        elif p.change_within_seconds is not None and e.kind == "change_events":
            observed = True
            if any(
                -90 <= c["seconds_before_onset"] <= p.change_within_seconds for c in f["changes"]
            ):
                ids.append(e.evidence_id)
        elif p.stopped_stream and e.kind == "data_quality":
            observed = True
            if p.stopped_stream in f["stopped_streams"]:
                ids.append(e.evidence_id)
    return Match(p, ids, observed)


def _service_impact(
    evidence: Sequence[EvidenceRecord], service: str, core: Sequence[Signal]
) -> bool:
    return any(
        e.kind == "metric_comparison" and e.service == service and e.facts["state"] == "abnormal"
        and e.facts["metric"] in core
        for e in evidence
    )  # fmt: skip


def assess_one(
    cause_id: str,
    policy: CausePolicy,
    component: str,
    evidence: Sequence[EvidenceRecord],
    core: Sequence[Signal],
) -> Assessment:
    def run(patterns: Sequence[Pattern]) -> list[Match]:
        return [match(p.bind(component), evidence) for p in patterns]

    sources = {e.evidence_id: e.source for e in evidence}
    primary, corroborating = run(policy.primary), run(policy.corroborating)
    counter = sorted({i for x in run(policy.contrary) for i in x.ids})
    excluded = sorted({i for x in run(policy.excluded_by) for i in x.ids})
    distinguishing = run(policy.distinguishing)
    missing = [
        f"{x.pattern.describe()} is unavailable"
        for x in [*primary, *distinguishing]
        if not x.observed and not x
    ]
    hits = [x for x in primary if x]
    if not hits or excluded:
        unseen = primary and not any(x.observed for x in primary)
        possible = unseen and _service_impact(evidence, component, core) and not excluded
        verdict = "undetermined" if possible else "unsupported"
        return Assessment(cause_id, component, verdict, "none", [], counter + excluded, missing)
    lead_ids, lead_signal = set(hits[0].ids), hits[0].pattern.signal
    extra = [x for x in corroborating if set(x.ids) - lead_ids and x.pattern.signal != lead_signal]
    support = sorted({i for x in [*hits, *extra] for i in x.ids})
    if counter:
        return Assessment(cause_id, component, "conflicting", "weak", support, counter, missing)
    if not extra:
        return Assessment(cause_id, component, "plausible", "weak", support, counter, missing)
    unresolved = any(not x.observed for x in distinguishing) and not any(run(policy.direct))
    if unresolved:
        return Assessment(cause_id, component, "plausible", "weak", support, counter, missing)
    strong = len({sources[i] for i in support}) >= 2 and len(support) >= 3
    strength = "strong" if strong else "moderate"
    return Assessment(cause_id, component, "supported", strength, support, counter, missing)


def assess(
    policy: EvidencePolicy, evidence: Sequence[EvidenceRecord], services: Sequence[str]
) -> dict[str, Assessment]:
    """Best assessment per cause over the services in scope."""
    out = {}
    for cause_id, c in policy.causes.items():
        if not c.primary:
            continue
        components = list(services) if c.component == "*" else [c.component]
        options = [
            assess_one(cause_id, c, s, evidence, policy.core_signals)
            for s in components
            if s in services
        ]
        if options:
            out[cause_id] = max(options, key=lambda a: (_RANK[a.verdict], _STRENGTH[a.strength]))
    for cause_id, a in out.items():
        causes = policy.causes[cause_id].explained_by
        if a.verdict in ("supported", "plausible") and any(
            x in out and out[x].verdict == "supported" for x in causes
        ):
            a.verdict = "secondary"
    return out
