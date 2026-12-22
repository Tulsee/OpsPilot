from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints

from opspilot.schemas.common import StrictModel

Disposition = Literal[
    "supported_hypothesis",
    "multiple_plausible_causes",
    "insufficient_evidence",
    "conflicting_evidence",
    "no_anomaly_observed",
    "investigation_error",
]
Verdict = Literal[
    "supported", "secondary", "conflicting", "plausible", "undetermined", "unsupported"
]
EvidenceId = Annotated[str, StringConstraints(max_length=16)]
Label = Annotated[str, StringConstraints(max_length=64)]


class Hypothesis(StrictModel):
    """A candidate cause as proposed by the playbook or by the model. Not yet verified."""

    cause_id: Label
    affected_component: Label
    supporting_evidence_ids: list[EvidenceId] = Field(default_factory=list, max_length=12)
    counterevidence_ids: list[EvidenceId] = Field(default_factory=list, max_length=12)
    guidance_ids: list[EvidenceId] = Field(default_factory=list, max_length=6)
    missing_information: list[Annotated[str, StringConstraints(max_length=200)]] = Field(
        default_factory=list, max_length=6
    )
    reasoning_summary: Annotated[str, StringConstraints(max_length=600)] = ""
    next_check_ids: list[Label] = Field(default_factory=list, max_length=6)


class VerifiedHypothesis(Hypothesis):
    verdict: Verdict
    strength: Literal["none", "weak", "moderate", "strong"]
    origin: Literal["playbook", "model", "verifier"]
    issues: list[str] = []
    model_text: bool = False  # reasoning_summary is model prose, not rendered from facts


class Verification(StrictModel):
    disposition: Disposition
    findings: list[VerifiedHypothesis] = []
    alternatives: list[str] = []
    missing_information: list[str] = []
    issues: list[str] = []
    citations_checked: int = 0
    citations_valid: int = 0


ReportPayload = dict[str, Any]
