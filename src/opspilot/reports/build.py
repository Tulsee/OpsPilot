"""Builds the structured report from the ledger and the verification result."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from opspilot.schemas.evidence import EvidenceRecord
from opspilot.schemas.reports import ReportPayload, Verification
from opspilot.storage import models as m
from opspilot.timeutil import from_us, iso
from opspilot.tools.scope import InvestigationScope
from opspilot.verification.facts import describe
from opspilot.verification.policy import EvidencePolicy

LIMITATIONS = [
    "A supported hypothesis is not independently confirmed causation.",
    "Metrics that move together may share a cause that was not observed.",
]


def _matrix(evidence: Sequence[EvidenceRecord]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for e in evidence:
        if e.kind == "metric_comparison" and e.service:
            f = e.facts
            out.setdefault(f["metric"], {})[e.service] = {
                "state": f["state"], "value": f["value"], "baseline": f["baseline"],
                "unit": f["unit"], "evidence_id": e.evidence_id,
            }  # fmt: skip
    return out


def _timeline(evidence: Sequence[EvidenceRecord]) -> list[dict[str, str]]:
    rows = []
    for e in evidence:
        if e.kind == "incident_summary":
            rows += [
                {
                    "time": a["started"],
                    "text": f"{a['service']}: {a['signal']} began",
                    "evidence_id": e.evidence_id,
                }
                for a in e.facts["alerts"]
            ]
        elif e.kind == "change_events":
            rows += [
                {
                    "time": c["event_time"],
                    "text": f"{e.service} {c['version']}: {c['summary']}",
                    "evidence_id": e.evidence_id,
                }
                for c in e.facts["changes"]
            ]
        elif e.kind == "trace_summary" and e.facts["traces"]:
            t = e.facts["traces"][0]
            rows.append({"time": t["start"], "text": f"slowest sampled trace through {e.service}: {t['duration_ms']:g} ms", "evidence_id": e.evidence_id})  # fmt: skip
    return sorted(rows, key=lambda r: (r["time"], r["text"]))


def build_payload(
    incident: m.Incident, investigation: m.Investigation, scope: InvestigationScope,
    evidence: Sequence[EvidenceRecord], verification: Verification, policy: EvidencePolicy,
    warnings: Sequence[str], run_info: dict[str, Any],
) -> ReportPayload:  # fmt: skip
    entry = scope.affected[0]
    impact = [
        e for e in evidence
        if e.kind == "metric_comparison" and e.service in scope.affected
        and e.facts["metric"] in ("http_p95_latency", "http_error_rate", "http_request_rate")
        and e.facts["state"] != "not_applicable"
    ]  # fmt: skip
    quality = [e for e in evidence if e.kind == "data_quality"]
    used = {i for f in verification.findings for i in f.next_check_ids[:3] if f.verdict in ("supported", "conflicting", "plausible")}  # fmt: skip
    if verification.disposition in ("insufficient_evidence", "multiple_plausible_causes"):
        used.add("collect_missing_signal")
    if verification.disposition not in ("supported_hypothesis", "no_anomaly_observed"):
        used.add("request_engineer_review")
    return {
        "schema_version": "1",
        "incident": {
            "incident_id": incident.incident_id, "title": incident.title, "severity": incident.severity,
            "environment": incident.environment, "origin": incident.origin, "entry_service": entry,
            "affected_services": scope.affected, "source_kind": scope.source_kind,
        },
        "interval": {
            "start": iso(scope.window_start), "end": iso(scope.window_end), "as_of": iso(scope.as_of),
            "baseline_start": iso(scope.baseline_start), "baseline_end": iso(scope.baseline_end),
        },
        "data_quality": [
            {"service": e.service, "statement": describe(e), "evidence_id": e.evidence_id} for e in quality
        ],
        "impact": [
            {"statement": describe(e), "sample_count": e.facts["sample_count"], "evidence_id": e.evidence_id}
            for e in impact
        ],
        "timeline": _timeline(evidence),
        "matrix": _matrix(evidence),
        "disposition": verification.disposition,
        "hypotheses": [
            {**f.model_dump(), "description": policy.causes[f.cause_id].description}
            for f in verification.findings
        ],
        "alternatives": verification.alternatives,
        "missing_information": verification.missing_information,
        "next_checks": [{"id": i, "text": policy.next_checks[i]} for i in policy.next_checks if i in used],
        "guidance": [
            {
                "evidence_id": e.evidence_id, "title": e.facts["title"], "revision": e.facts["revision"],
                "section": e.facts["section"], "excerpt": e.facts["excerpt"],
            }
            for e in evidence if e.kind == "document"
        ],
        "evidence": [
            {"evidence_id": e.evidence_id, "kind": e.kind, "service": e.service, "status": e.status,
             "statement": describe(e)}
            for e in evidence
        ],
        "verification": {
            "issues": verification.issues, "citations_checked": verification.citations_checked,
            "citations_valid": verification.citations_valid,
        },
        "warnings": list(warnings),
        "limitations": LIMITATIONS
        + (["Telemetry comes from a synthetic laboratory; storage stages are simulated."]
           if scope.source_kind.startswith("synthetic") else []),
        "run": {
            "investigation_id": investigation.investigation_id, "mode": investigation.mode,
            "index_version": scope.index_version, "topology_version": scope.topology_version,
            "policy_version": policy.version, "created": iso(from_us(investigation.created_us)),
            **run_info,
        },
    }  # fmt: skip
