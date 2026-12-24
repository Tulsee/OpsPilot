"""Request and response models. Unknown request fields, such as a tenant, are refused."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints

from opspilot.schemas.common import ServiceName, StrictModel, UtcDatetime
from opspilot.telemetry.repository import Signal

Note = Annotated[str, StringConstraints(max_length=2000)]


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorBody


class ManualIncident(StrictModel):
    run_id: Annotated[str, StringConstraints(max_length=96)]
    services: list[ServiceName] = Field(min_length=1, max_length=20)
    start: UtcDatetime
    end: UtcDatetime
    title: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class VersionedAction(StrictModel):
    version: int = Field(ge=1)


class Resolution(VersionedAction):
    note: Note = ""


class InvestigationRequest(StrictModel):
    mode: Literal["agentic", "playbook"] = "agentic"
    as_of: UtcDatetime | None = None


class FindingEditIn(StrictModel):
    cause_id: Annotated[str, StringConstraints(max_length=64)]
    reasoning_summary: Annotated[str, StringConstraints(max_length=600)]
    supporting_evidence_ids: list[Annotated[str, StringConstraints(max_length=16)]] = Field(
        max_length=12
    )


class ReviewRequest(StrictModel):
    revision: int = Field(ge=1)
    decision: Literal["approve", "edit", "reject", "request_more_evidence"]
    note: Note = ""
    edits: list[FindingEditIn] = Field(default_factory=list, max_length=8)
    as_of: UtcDatetime | None = None


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


class RunOut(BaseModel):
    run_id: str
    environment: str
    source_kind: str
    status: str
    start: datetime | None
    end: datetime | None
    counts: dict[str, Any]


class Headline(BaseModel):
    signal: Signal
    unit: str
    value: float | None


class ServiceHealth(BaseModel):
    id: str
    owner: str
    criticality: str
    dependencies: list[str]
    health: Literal["ok", "incident", "stale", "unknown"]
    freshness_seconds: float | None
    coverage: float
    missing_streams: list[str]
    headline: list[Headline]
    open_incidents: int


class ServicesOut(BaseModel):
    run_id: str | None
    source_kind: str | None
    window_start: datetime | None
    window_end: datetime | None
    open_incidents: int
    signals: list[Signal]
    items: list[ServiceHealth]


class MetricPoint(BaseModel):
    start: datetime
    value: float | None
    status: str
    sample_count: int
    coverage: float


class MetricsOut(BaseModel):
    service: str
    signal: Signal
    unit: str
    step_seconds: int
    run_id: str
    points: list[MetricPoint]


class IncidentOut(BaseModel):
    incident_id: str
    title: str
    environment: str
    run_id: str
    services: list[str]
    severity: str
    status: str
    origin: str
    start: datetime
    last_seen: datetime
    recovered: datetime | None
    version: int
    latest_investigation: dict[str, Any] | None = None


class IncidentDetail(IncidentOut):
    impact: dict[str, Any]
    alerts: list[dict[str, Any]]
    events: list[dict[str, Any]]
    investigations: list[dict[str, Any]]
    topology: dict[str, list[str]]
    changes: list[dict[str, Any]]
    interval: dict[str, datetime]
    default_cutoff: datetime
    confirmed_causes: list[dict[str, Any]]
    cause_options: list[str]


class EndpointOut(BaseModel):
    service: str
    route: str
    requests: int
    errors: int
    error_rate: float
    p95_ms: float | None


class EndpointsOut(BaseModel):
    """Failing endpoints first, then slow ones. Healthy endpoints are only counted."""

    start: datetime
    end: datetime
    slow_ms: float | None
    measured: int
    hidden: int
    items: list[EndpointOut]


class SplitRequest(StrictModel):
    version: int
    alert_ids: Annotated[
        list[Annotated[str, StringConstraints(max_length=96)]], Field(max_length=100)
    ]


class MergeRequest(StrictModel):
    version: int
    other_id: Annotated[str, StringConstraints(max_length=32)]
    other_version: int


class CauseConfirmation(StrictModel):
    version: int
    cause_id: Annotated[str, StringConstraints(max_length=64)]
    service: Annotated[str, StringConstraints(max_length=64)]
    basis: Annotated[str, StringConstraints(max_length=2000)]


class PostmortemDraft(BaseModel):
    title: str
    body: str


class PostmortemIn(StrictModel):
    title: Annotated[str, StringConstraints(min_length=3, max_length=150)]
    body: Annotated[str, StringConstraints(min_length=10, max_length=20_000)]


class PostmortemOut(BaseModel):
    doc_id: str
    revision: int
    index_job: str


class InvestigationAccepted(BaseModel):
    investigation_id: str
    incident_id: str
    status: str
    status_url: str


class InvestigationOut(BaseModel):
    investigation_id: str
    incident_id: str
    parent_id: str | None
    mode: str
    as_of: datetime
    status: str
    stage: str
    disposition: str | None
    tool_calls_used: int
    tool_calls_limit: int
    model_calls_used: int
    model_calls_limit: int
    compute_ms: int
    cancel_requested: bool
    draft_report_id: str | None
    warnings: list[str]
    error: str | None
    scope: dict[str, Any]
    created: datetime
    finished: datetime | None


class EventOut(BaseModel):
    seq: int
    at: datetime
    stage: str
    message: str


class EventsOut(BaseModel):
    items: list[EventOut]


class EvidenceOut(BaseModel):
    evidence_id: str
    kind: str
    source: str
    source_kind: str
    service: str | None
    window_start: datetime | None
    window_end: datetime | None
    as_of: datetime
    status: str
    statement: str
    facts: dict[str, Any]
    query_id: str
    digest: str
    tool: str


class ToolCallOut(BaseModel):
    seq: int
    tool: str
    tool_version: str
    arguments: dict[str, Any]
    purpose: str
    status: str
    elapsed_ms: float
    evidence_ids: list[str]
    error: str | None


class ToolCallsOut(BaseModel):
    items: list[ToolCallOut]


class ReviewOut(BaseModel):
    review_id: str
    reviewer: str
    decision: str
    note: str
    at: datetime


class ReportOut(BaseModel):
    report_id: str
    investigation_id: str
    revision: int
    disposition: str
    status: str
    origin: str
    created: datetime
    payload: dict[str, Any]
    reviews: list[ReviewOut]


class ReportsOut(BaseModel):
    items: list[ReportOut]


class ReviewAccepted(BaseModel):
    review_id: str
    investigation_id: str
    status_url: str


class DocumentOut(BaseModel):
    doc_id: str
    revision: int
    title: str
    kind: str
    status: str
    services: list[str]
    owner: str
    valid_from: datetime
    valid_until: datetime | None
    checksum: str


class DocumentsOut(BaseModel):
    index: dict[str, Any]
    items: list[DocumentOut]


class JobOut(BaseModel):
    job_id: str
    kind: str
    status: str
    error: str | None


class EvaluationOut(BaseModel):
    available: bool
    summary: dict[str, Any] | None
