"""Application tables. All timestamps are UTC epoch microseconds (``*_us``)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


def pk(length: int = 96) -> Mapped[str]:
    return mapped_column(String(length), primary_key=True)


def us(**kw: Any) -> Mapped[int]:
    return mapped_column(BigInteger, **kw)


def us_opt() -> Mapped[int | None]:
    return mapped_column(BigInteger, nullable=True)


# --- catalog and telemetry -------------------------------------------------


class Service(Base):
    __tablename__ = "services"
    id: Mapped[str] = pk(64)
    environment: Mapped[str] = pk(64)
    owner: Mapped[str] = mapped_column(String(128))
    criticality: Mapped[str] = mapped_column(String(16))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    topology_version: Mapped[str] = mapped_column(String(32))


class DependencyEdge(Base):
    __tablename__ = "dependency_edges"
    source: Mapped[str] = pk(64)
    target: Mapped[str] = pk(64)
    topology_version: Mapped[str] = pk(32)
    origin: Mapped[str] = mapped_column(String(16), primary_key=True)  # declared | observed
    valid_from_us: Mapped[int] = us()
    valid_until_us: Mapped[int | None] = us_opt()


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"
    run_id: Mapped[str] = pk()
    environment: Mapped[str] = mapped_column(String(64))
    source_kind: Mapped[str] = mapped_column(String(32))
    manifest_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    cursor: Mapped[dict[str, Any]]
    counts: Mapped[dict[str, Any]]
    start_us: Mapped[int | None] = us_opt()
    end_us: Mapped[int | None] = us_opt()
    watermark_us: Mapped[int | None] = us_opt()
    created_us: Mapped[int] = us()


class _Telemetry:
    run_id: Mapped[str] = pk()
    environment: Mapped[str] = mapped_column(String(64))
    service: Mapped[str] = mapped_column(String(64))
    observed_us: Mapped[int] = us()
    source_kind: Mapped[str] = mapped_column(String(32))


class Log(_Telemetry, Base):
    __tablename__ = "logs"
    event_id: Mapped[str] = pk()
    event_us: Mapped[int] = us()
    severity: Mapped[str] = mapped_column(String(16))
    event_code: Mapped[str | None] = mapped_column(String(64))
    template_id: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text)
    trace_id: Mapped[str | None] = mapped_column(String(32))
    attributes: Mapped[dict[str, Any]]
    __table_args__ = (
        Index("ix_logs_scope", "run_id", "service", "event_us"),
        Index("ix_logs_service_time", "service", "event_us"),
        Index("ix_logs_trace", "trace_id"),
    )


class MetricSample(_Telemetry, Base):
    __tablename__ = "metric_samples"
    sample_id: Mapped[str] = pk()
    series_id: Mapped[str] = mapped_column(String(128))
    event_us: Mapped[int] = us()
    metric: Mapped[str] = mapped_column(String(64))
    statistic: Mapped[str] = mapped_column(String(16))
    unit: Mapped[str] = mapped_column(String(16))
    value: Mapped[float] = mapped_column(Float)
    labels: Mapped[dict[str, Any]]
    bucket_le: Mapped[float | None] = mapped_column(Float)
    __table_args__ = (Index("ix_metrics_scope", "run_id", "service", "metric", "event_us"),)


class SpanRow(_Telemetry, Base):
    __tablename__ = "spans"
    trace_id: Mapped[str] = pk(32)
    span_id: Mapped[str] = pk(16)
    parent_span_id: Mapped[str | None] = mapped_column(String(16))
    operation: Mapped[str] = mapped_column(String(128))
    start_us: Mapped[int] = us()
    end_us: Mapped[int] = us()
    status: Mapped[str] = mapped_column(String(16))
    attributes: Mapped[dict[str, Any]]
    __table_args__ = (
        Index("ix_spans_scope", "run_id", "service", "start_us"),
        Index("ix_spans_trace", "trace_id"),
    )


class ChangeEventRow(_Telemetry, Base):
    __tablename__ = "change_events"
    change_id: Mapped[str] = pk()
    event_us: Mapped[int] = us()
    version: Mapped[str] = mapped_column(String(64))
    summary: Mapped[str] = mapped_column(Text)


class FeatureWindow(Base):
    __tablename__ = "feature_windows"
    run_id: Mapped[str] = pk()
    service: Mapped[str] = pk(64)
    start_us: Mapped[int] = us(primary_key=True)
    feature_version: Mapped[str] = pk(32)
    end_us: Mapped[int] = us()
    features: Mapped[dict[str, Any]]
    coverage: Mapped[float] = mapped_column(Float)


# --- detection and incidents -----------------------------------------------


class Alert(Base):
    __tablename__ = "alerts"
    alert_id: Mapped[str] = pk()
    run_id: Mapped[str] = mapped_column(String(96), index=True)
    environment: Mapped[str] = mapped_column(String(64))
    service: Mapped[str] = mapped_column(String(64))
    signal: Mapped[str] = mapped_column(String(64))
    detector_version: Mapped[str] = mapped_column(String(64))
    start_us: Mapped[int] = us()
    end_us: Mapped[int] = us()
    severity: Mapped[str] = mapped_column(String(16))
    metric: Mapped[str] = mapped_column(String(64))
    score: Mapped[float | None] = mapped_column(Float)
    threshold: Mapped[float | None] = mapped_column(Float)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    evidence_ref: Mapped[dict[str, Any]]


class Incident(Base):
    __tablename__ = "incidents"
    incident_id: Mapped[str] = pk()
    number: Mapped[int] = mapped_column(Integer, unique=True)
    environment: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str] = mapped_column(String(96), index=True)
    title: Mapped[str] = mapped_column(String(200))
    services: Mapped[list[Any]]
    start_us: Mapped[int] = us()
    last_seen_us: Mapped[int] = us()
    recovered_us: Mapped[int | None] = us_opt()
    status: Mapped[str] = mapped_column(String(16))
    severity: Mapped[str] = mapped_column(String(16))
    origin: Mapped[str] = mapped_column(String(16))  # detector | manual
    impact: Mapped[dict[str, Any]]
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_us: Mapped[int] = us()
    __table_args__ = (Index("ix_incidents_status", "status", "last_seen_us"),)


class IncidentAlert(Base):
    __tablename__ = "incident_alerts"
    incident_id: Mapped[str] = mapped_column(ForeignKey("incidents.incident_id"), primary_key=True)
    alert_id: Mapped[str] = mapped_column(ForeignKey("alerts.alert_id"), primary_key=True)


class IncidentEvent(Base):
    __tablename__ = "incident_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_id: Mapped[str] = mapped_column(ForeignKey("incidents.incident_id"), index=True)
    at_us: Mapped[int] = us()
    actor: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(32))
    detail: Mapped[dict[str, Any]]


# --- investigations --------------------------------------------------------


class Investigation(Base):
    __tablename__ = "investigations"
    investigation_id: Mapped[str] = pk()
    incident_id: Mapped[str] = mapped_column(ForeignKey("incidents.incident_id"), index=True)
    parent_id: Mapped[str | None] = mapped_column(String(96))
    mode: Mapped[str] = mapped_column(String(16))
    as_of_us: Mapped[int] = us()
    scope: Mapped[dict[str, Any]]
    config: Mapped[dict[str, Any]]
    status: Mapped[str] = mapped_column(String(20))
    stage: Mapped[str] = mapped_column(String(32))
    disposition: Mapped[str | None] = mapped_column(String(32))
    tool_calls_used: Mapped[int] = mapped_column(Integer, default=0)
    llm_calls_used: Mapped[int] = mapped_column(Integer, default=0)
    compute_ms: Mapped[int] = mapped_column(Integer, default=0)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    warnings: Mapped[list[Any]]
    error: Mapped[str | None] = mapped_column(String(500))
    created_us: Mapped[int] = us()
    finished_us: Mapped[int | None] = us_opt()


class InvestigationEvent(Base):
    __tablename__ = "investigation_events"
    investigation_id: Mapped[str] = mapped_column(
        ForeignKey("investigations.investigation_id"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    at_us: Mapped[int] = us()
    stage: Mapped[str] = mapped_column(String(32))
    message: Mapped[str] = mapped_column(String(500))


class Job(Base):
    __tablename__ = "jobs"
    job_id: Mapped[str] = pk()
    kind: Mapped[str] = mapped_column(String(16))
    investigation_id: Mapped[str | None] = mapped_column(
        ForeignKey("investigations.investigation_id"), index=True
    )
    status: Mapped[str] = mapped_column(String(16))
    lease_owner: Mapped[str | None] = mapped_column(String(64))
    lease_until_us: Mapped[int | None] = us_opt()
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]]
    error: Mapped[str | None] = mapped_column(String(500))
    created_us: Mapped[int] = us()
    __table_args__ = (Index("ix_jobs_state", "status", "lease_until_us"),)


class ToolCall(Base):
    __tablename__ = "tool_calls"
    investigation_id: Mapped[str] = mapped_column(
        ForeignKey("investigations.investigation_id"), primary_key=True
    )
    request_hash: Mapped[str] = pk(64)
    seq: Mapped[int] = mapped_column(Integer)
    tool: Mapped[str] = mapped_column(String(64))
    tool_version: Mapped[str] = mapped_column(String(16))
    arguments: Mapped[dict[str, Any]]
    purpose: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16))
    elapsed_ms: Mapped[float] = mapped_column(Float)
    evidence_ids: Mapped[list[Any]]
    error: Mapped[str | None] = mapped_column(String(200))
    created_us: Mapped[int] = us()


class Evidence(Base):
    """Append-only. A database trigger rejects updates."""

    __tablename__ = "evidence"
    investigation_id: Mapped[str] = mapped_column(
        ForeignKey("investigations.investigation_id"), primary_key=True
    )
    evidence_id: Mapped[str] = pk(16)
    kind: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(32))
    source_kind: Mapped[str] = mapped_column(String(32))
    service: Mapped[str | None] = mapped_column(String(64))
    window_start_us: Mapped[int | None] = us_opt()
    window_end_us: Mapped[int | None] = us_opt()
    as_of_us: Mapped[int] = us()
    status: Mapped[str] = mapped_column(String(16))
    facts: Mapped[dict[str, Any]]
    query_id: Mapped[str] = mapped_column(String(64))
    digest: Mapped[str] = mapped_column(String(64))
    tool: Mapped[str] = mapped_column(String(64))
    created_us: Mapped[int] = us()


# --- knowledge, reports, audit ---------------------------------------------


class Document(Base):
    __tablename__ = "documents"
    doc_id: Mapped[str] = pk()
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    services: Mapped[list[Any]]
    published_us: Mapped[int] = us()
    valid_from_us: Mapped[int] = us()
    valid_until_us: Mapped[int | None] = us_opt()
    owner: Mapped[str] = mapped_column(String(128))
    source: Mapped[str] = mapped_column(String(200))
    checksum: Mapped[str] = mapped_column(String(64))


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    chunk_id: Mapped[str] = pk(36)
    index_version: Mapped[str] = pk(32)
    doc_id: Mapped[str] = mapped_column(String(96))
    revision: Mapped[int] = mapped_column(Integer)
    section: Mapped[str] = mapped_column(String(300))
    text: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))


class IndexVersion(Base):
    __tablename__ = "index_versions"
    version: Mapped[str] = pk(32)
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    manifest: Mapped[dict[str, Any]]
    created_us: Mapped[int] = us()


class Report(Base):
    __tablename__ = "reports"
    report_id: Mapped[str] = pk()
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.investigation_id"))
    revision: Mapped[int] = mapped_column(Integer)
    disposition: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(20))  # draft|approved|rejected|superseded
    origin: Mapped[str] = mapped_column(String(16))  # system|human_edit
    payload: Mapped[dict[str, Any]]
    created_us: Mapped[int] = us()
    __table_args__ = (UniqueConstraint("investigation_id", "revision"),)


class Review(Base):
    __tablename__ = "reviews"
    review_id: Mapped[str] = pk()
    report_id: Mapped[str] = mapped_column(ForeignKey("reports.report_id"), index=True)
    report_revision: Mapped[int] = mapped_column(Integer)
    reviewer: Mapped[str] = mapped_column(String(64))
    decision: Mapped[str] = mapped_column(String(24))
    note: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]]
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    created_us: Mapped[int] = us()


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at_us: Mapped[int] = us()
    actor: Mapped[str] = mapped_column(String(64))
    resource: Mapped[str] = mapped_column(String(128), index=True)
    action: Mapped[str] = mapped_column(String(64))
    result: Mapped[str] = mapped_column(String(32))
    detail: Mapped[dict[str, Any]]
