"""Gates proposed hypotheses. The verifier, not the model, decides the disposition."""

from __future__ import annotations

from collections.abc import Sequence

from opspilot.schemas.evidence import EvidenceRecord
from opspilot.schemas.reports import Disposition, Hypothesis, Verification, VerifiedHypothesis
from opspilot.telemetry.repository import Signal
from opspilot.timeutil import parse_iso
from opspilot.tools.scope import InvestigationScope
from opspilot.verification.facts import describe, unverified_numbers
from opspilot.verification.policy import Assessment, EvidencePolicy, assess

_ORDER = {"supported": 0, "conflicting": 1, "plausible": 2, "secondary": 3, "undetermined": 4, "unsupported": 5}  # fmt: skip


class Verifier:
    def __init__(self, policy: EvidencePolicy) -> None:
        self.policy = policy

    def propose(
        self, scope: InvestigationScope, evidence: Sequence[EvidenceRecord]
    ) -> list[Hypothesis]:
        """Deterministic hypotheses used by the playbook and as the model fallback."""
        usable = [e for e in evidence if in_scope(e, scope) and e.kind != "document"]
        found = assess(self.policy, usable, scope.services).values()
        docs = [e.evidence_id for e in evidence if e.kind == "document" and in_scope(e, scope)]
        ranked = sorted(found, key=lambda a: (_ORDER[a.verdict], -len(a.support), a.cause_id))
        return [
            Hypothesis(
                cause_id=a.cause_id, affected_component=a.component,
                supporting_evidence_ids=a.support[:12], counterevidence_ids=a.counter[:12],
                guidance_ids=docs[:2], missing_information=a.missing[:6],
                next_check_ids=self.policy.causes[a.cause_id].next_checks,
            )
            for a in ranked
            if a.verdict in ("supported", "conflicting", "plausible")
        ][:4]  # fmt: skip

    def verify(
        self,
        scope: InvestigationScope,
        hypotheses: Sequence[Hypothesis],
        evidence: Sequence[EvidenceRecord],
        origin: str = "model",
    ) -> Verification:
        ledger = {e.evidence_id: e for e in evidence}
        usable = {i: e for i, e in ledger.items() if in_scope(e, scope)}
        telemetry = [e for e in usable.values() if e.kind != "document"]
        verdicts = assess(self.policy, telemetry, scope.services)
        issues: list[str] = []
        findings: list[VerifiedHypothesis] = []
        checked = valid = 0
        for h in hypotheses:
            if h.cause_id not in self.policy.causes:
                issues.append(f"unknown_cause:{h.cause_id[:40]}")
                continue
            if h.cause_id in {f.cause_id for f in findings}:
                issues.append(f"duplicate_cause:{h.cause_id}")
                continue
            finding, n, ok = self._check(h, verdicts.get(h.cause_id), ledger, usable, scope, origin)
            checked, valid = checked + n, valid + ok
            findings.append(finding)
        named = {f.cause_id for f in findings}
        for a in verdicts.values():
            if a.cause_id not in named and a.verdict in ("supported", "conflicting"):
                findings.append(self._added(a, usable))
        findings.sort(key=lambda f: _ORDER[f.verdict])
        supported = {f.cause_id for f in findings if f.verdict == "supported"}
        return Verification(
            disposition=self._disposition(verdicts, telemetry),
            findings=findings,
            alternatives=[
                a.cause_id
                for a in sorted(verdicts.values(), key=lambda a: _ORDER[a.verdict])
                if a.verdict in ("plausible", "secondary", "undetermined")
                and a.cause_id not in supported
            ],
            missing_information=sorted(
                {
                    x
                    for a in verdicts.values()
                    if a.verdict in ("supported", "plausible", "undetermined", "conflicting")
                    for x in a.missing
                }
            ),
            issues=issues,
            citations_checked=checked,
            citations_valid=valid,
        )

    def _check(
        self, h: Hypothesis, a: Assessment | None, ledger: dict[str, EvidenceRecord],
        usable: dict[str, EvidenceRecord], scope: InvestigationScope, origin: str,
    ) -> tuple[VerifiedHypothesis, int, int]:  # fmt: skip
        issues: list[str] = []
        valid = 0

        def resolve(ids: Sequence[str]) -> list[EvidenceRecord]:
            nonlocal valid
            out = []
            for i in dict.fromkeys(ids):
                if i not in ledger:
                    issues.append(f"unknown_citation:{i}")
                elif i not in usable:
                    e = ledger[i]
                    stale = e.kind == "document" and _stale(e, scope)
                    issues.append(f"{'stale_guidance' if stale else 'out_of_scope_citation'}:{i}")
                else:
                    valid += 1
                    out.append(ledger[i])
            return out

        cited = resolve(h.supporting_evidence_ids)
        counter = resolve(h.counterevidence_ids)
        guidance = [e.evidence_id for e in resolve(h.guidance_ids) if e.kind == "document"]
        for e in cited:
            if e.kind == "document":
                issues.append(f"document_is_not_observation:{e.evidence_id}")
                if e.evidence_id not in guidance:
                    guidance.append(e.evidence_id)
        observed = [e.evidence_id for e in cited if e.kind != "document"]
        matched = a.support if a else []
        for i in observed:
            if i not in matched:
                issues.append(f"citation_does_not_support_cause:{i}")
        support = [i for i in observed if i in matched]
        if matched and set(matched) - set(support):
            if not support:
                issues.append("support_added_by_verifier")
            support += [i for i in matched if i not in support]
        counter_ids = list(
            dict.fromkeys([*(e.evidence_id for e in counter), *(a.counter if a else [])])
        )
        facts = [usable[i] for i in [*support, *counter_ids] if i in usable]
        summary = h.reasoning_summary.strip()
        wrong = unverified_numbers(summary, facts)
        issues += [f"unverified_number:{x}" for x in wrong]
        from_model = origin == "model" and bool(summary) and not wrong
        if not from_model:
            summary = self._summary(support, usable)
        checks = [c for c in h.next_check_ids if c in self.policy.next_checks]
        issues += [
            f"blocked_check:{c}" for c in h.next_check_ids if c not in self.policy.next_checks
        ]
        checks += [c for c in self.policy.causes[h.cause_id].next_checks if c not in checks]
        n = (
            len({*h.supporting_evidence_ids})
            + len({*h.counterevidence_ids})
            + len({*h.guidance_ids})
        )
        finding = VerifiedHypothesis(
            cause_id=h.cause_id,
            affected_component=a.component if a else h.affected_component,
            supporting_evidence_ids=support[:12],
            counterevidence_ids=[i for i in counter_ids if i not in support][:12],
            guidance_ids=guidance[:6],
            missing_information=list(a.missing if a else [])[:6],
            reasoning_summary=summary[:600],
            next_check_ids=checks[:6],
            verdict=a.verdict if a else "unsupported",  # type: ignore[arg-type]
            strength=a.strength if a else "none",  # type: ignore[arg-type]
            origin=origin,  # type: ignore[arg-type]
            issues=issues,
            model_text=from_model,
        )
        return finding, n, valid

    def _added(self, a: Assessment, usable: dict[str, EvidenceRecord]) -> VerifiedHypothesis:
        return VerifiedHypothesis(
            cause_id=a.cause_id, affected_component=a.component,
            supporting_evidence_ids=a.support[:12], counterevidence_ids=a.counter[:12],
            missing_information=a.missing[:6], reasoning_summary=self._summary(a.support, usable),
            next_check_ids=self.policy.causes[a.cause_id].next_checks,
            verdict=a.verdict, strength=a.strength, origin="verifier",  # type: ignore[arg-type]
        )  # fmt: skip

    @staticmethod
    def _summary(ids: Sequence[str], usable: dict[str, EvidenceRecord]) -> str:
        parts = [f"{describe(usable[i])} [{i}]" for i in ids[:4]]
        return ("; ".join(parts) + ".")[:600] if parts else "No observation supports this cause."

    def _disposition(
        self, verdicts: dict[str, Assessment], telemetry: Sequence[EvidenceRecord]
    ) -> Disposition:
        if not telemetry:
            return "investigation_error"
        by = {v: [a for a in verdicts.values() if a.verdict == v] for v in _ORDER}
        if len(by["supported"]) == 1 and not by["conflicting"]:
            return "supported_hypothesis"
        if by["supported"]:
            return "multiple_plausible_causes"
        if by["conflicting"]:
            return "conflicting_evidence"
        if len(by["plausible"]) >= 2 or (by["plausible"] and by["undetermined"]):
            return "multiple_plausible_causes"
        metrics = [e for e in telemetry if e.kind == "metric_comparison"]
        symptoms = [e for e in metrics if e.facts["state"] == "abnormal" and e.facts["metric"] != Signal.REQUEST_RATE.value]  # fmt: skip
        stopped = any(e.kind == "data_quality" and e.facts["stopped_streams"] for e in telemetry)
        healthy = {
            (e.service, e.facts["metric"])
            for e in metrics
            if e.facts["state"] == "normal" and e.status == "ok"
        }
        covered = any(
            all((s, x) in healthy for x in self.policy.core_signals)
            for s in {e.service for e in metrics}
        )
        if not symptoms and not stopped and not by["plausible"] and covered:
            return "no_anomaly_observed"
        return "insufficient_evidence"


def _stale(e: EvidenceRecord, scope: InvestigationScope) -> bool:
    until, start = e.facts.get("valid_until"), e.facts.get("valid_from")
    return bool(until and parse_iso(until) <= scope.as_of) or bool(
        start and parse_iso(start) > scope.as_of
    )


def in_scope(e: EvidenceRecord, scope: InvestigationScope) -> bool:
    if e.investigation_id != scope.investigation_id or e.as_of != scope.as_of:
        return False
    if e.service is not None and e.service not in scope.services:
        return False
    if e.window_end is not None and e.window_end > scope.as_of:
        return False
    return not (e.kind == "document" and _stale(e, scope))
