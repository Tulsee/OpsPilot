"""Canonical telemetry records. Counters and histogram buckets stay cumulative."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import cached_property
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from opspilot.schemas.common import OpaqueId, ServiceName, SourceKind, StrictModel, UtcDatetime

MetricKind = Literal["counter", "histogram", "gauge"]
Statistic = Literal["counter", "bucket", "count", "sum", "gauge"]


@dataclass(frozen=True)
class MetricDef:
    kind: MetricKind
    unit: str


METRICS: dict[str, MetricDef] = {
    "http_requests_total": MetricDef("counter", "requests"),
    "http_request_duration_seconds": MetricDef("histogram", "seconds"),
    "dependency_requests_total": MetricDef("counter", "requests"),
    "dependency_request_duration_seconds": MetricDef("histogram", "seconds"),
    "db_pool_wait_seconds": MetricDef("histogram", "seconds"),
    "db_query_duration_seconds": MetricDef("histogram", "seconds"),
    "queue_delay_seconds": MetricDef("histogram", "seconds"),
    "process_resident_memory_bytes": MetricDef("gauge", "bytes"),
    "process_cpu_seconds_total": MetricDef("counter", "seconds"),
    # ISP/NOC adapter (synthetic or authorised aggregate data only)
    "link_utilization_ratio": MetricDef("gauge", "ratio"),
    "link_packet_loss_ratio": MetricDef("gauge", "ratio"),
    "link_latency_ms": MetricDef("gauge", "ms"),
}
_STATS: dict[str, set[str]] = {
    "counter": {"counter"},
    "histogram": {"bucket", "count", "sum"},
    "gauge": {"gauge"},
}

ShortText = Annotated[str, StringConstraints(max_length=256)]
Attributes = Annotated[dict[str, ShortText], Field(max_length=16)]


class _Record(StrictModel):
    run_id: OpaqueId
    observed_at: UtcDatetime
    service: ServiceName
    environment: ServiceName
    source_kind: SourceKind


class LogRecord(_Record):
    event_id: OpaqueId
    event_time: UtcDatetime
    severity: Literal["DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"]
    message: str = Field(max_length=4000)
    event_code: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{0,63}$")] | None = None
    trace_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")] | None = None
    attributes: Attributes = {}


class MetricSample(_Record):
    sample_id: OpaqueId
    event_time: UtcDatetime
    metric: str
    statistic: Statistic
    unit: str
    value: float
    labels: Attributes = {}
    bucket_le: float | None = None

    @model_validator(mode="after")
    def _semantics(self) -> MetricSample:
        d = METRICS.get(self.metric)
        if d is None:
            raise ValueError("unknown metric")
        if self.unit != d.unit:
            raise ValueError(f"unit must be {d.unit}")
        if self.statistic not in _STATS[d.kind]:
            raise ValueError("statistic does not match metric kind")
        if (self.statistic == "bucket") != (self.bucket_le is not None):
            raise ValueError("bucket_le is required for, and only for, bucket samples")
        if self.value < 0:
            raise ValueError("value must be non-negative")
        return self

    @cached_property
    def series_id(self) -> str:
        key = json.dumps(
            [
                self.environment,
                self.service,
                self.metric,
                self.statistic,
                self.bucket_le,
                sorted(self.labels.items()),
            ]
        )
        return hashlib.sha256(key.encode()).hexdigest()[:24]


class Span(_Record):
    trace_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
    span_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]
    parent_span_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")] | None = None
    operation: str = Field(min_length=1, max_length=128)
    start_time: UtcDatetime
    end_time: UtcDatetime
    status: Literal["ok", "error", "unset"]
    attributes: Attributes = {}

    @model_validator(mode="after")
    def _duration(self) -> Span:
        if self.end_time < self.start_time:
            raise ValueError("negative span duration")
        return self

    @property
    def duration_ms(self) -> float:
        return (self.end_time - self.start_time).total_seconds() * 1000


class ChangeEvent(_Record):
    change_id: OpaqueId
    event_time: UtcDatetime
    version: str = Field(max_length=64)
    summary: str = Field(max_length=500)
