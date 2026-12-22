from __future__ import annotations

from typing import Any, Literal

from opspilot.schemas.common import StrictModel, UtcDatetime

EvidenceStatus = Literal["ok", "partial", "no_data", "unavailable", "error"]


class EvidenceDraft(StrictModel):
    """What a tool observed, before the ledger assigns an identity."""

    kind: str
    source: str
    query_id: str
    service: str | None = None
    window_start: UtcDatetime | None = None
    window_end: UtcDatetime | None = None
    status: EvidenceStatus = "ok"
    facts: dict[str, Any]


class EvidenceRecord(EvidenceDraft):
    investigation_id: str
    evidence_id: str
    source_kind: str
    as_of: UtcDatetime
    digest: str
    tool: str
