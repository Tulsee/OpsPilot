"""Deterministic telemetry queries. Missing data is reported as missing, never as zero."""

from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, NamedTuple

from sqlalchemy import ColumnElement, Engine, case, func, select

from opspilot.catalog import ServiceEntry
from opspilot.schemas.common import StrictModel, UtcDatetime
from opspilot.storage import models as m
from opspilot.timeutil import from_us, to_us

SCRAPE_SECONDS = 15
OK_COVERAGE = 0.8


class Signal(StrEnum):
    LATENCY_P95 = "http_p95_latency"
    LATENCY_P50 = "http_p50_latency"
    ERROR_RATE = "http_error_rate"
    REQUEST_RATE = "http_request_rate"
    POOL_WAIT = "db_pool_wait_p95"
    QUERY_DURATION = "db_query_p95"
    QUEUE_DELAY = "queue_delay_p95"
    DEPENDENCY_LATENCY = "dependency_p95_latency"
    DEPENDENCY_ERROR_RATE = "dependency_error_rate"
    LINK_UTILIZATION = "link_utilization"
    LINK_PACKET_LOSS = "link_packet_loss"
    LINK_LATENCY = "link_latency"


class SignalDef(NamedTuple):
    metric: str
    aggregation: str  # rate | error_rate | p95 | p50 | mean (gauges)
    unit: str


SIGNALS: dict[Signal, SignalDef] = {
    Signal.LATENCY_P95: SignalDef("http_request_duration_seconds", "p95", "ms"),
    Signal.LATENCY_P50: SignalDef("http_request_duration_seconds", "p50", "ms"),
    Signal.ERROR_RATE: SignalDef("http_requests_total", "error_rate", "ratio"),
    Signal.REQUEST_RATE: SignalDef("http_requests_total", "rate", "rps"),
    Signal.POOL_WAIT: SignalDef("db_pool_wait_seconds", "p95", "ms"),
    Signal.QUERY_DURATION: SignalDef("db_query_duration_seconds", "p95", "ms"),
    Signal.QUEUE_DELAY: SignalDef("queue_delay_seconds", "p95", "ms"),
    Signal.DEPENDENCY_LATENCY: SignalDef("dependency_request_duration_seconds", "p95", "ms"),
    Signal.DEPENDENCY_ERROR_RATE: SignalDef("dependency_requests_total", "error_rate", "ratio"),
    Signal.LINK_UTILIZATION: SignalDef("link_utilization_ratio", "mean", "ratio"),
    Signal.LINK_PACKET_LOSS: SignalDef("link_packet_loss_ratio", "mean", "ratio"),
    Signal.LINK_LATENCY: SignalDef("link_latency_ms", "mean", "ms"),
}


class TelemetryScope(StrictModel):
    """Server-constructed. Every query is confined to it."""

    run_id: str
    environment: str
    as_of: UtcDatetime


@dataclass(frozen=True)
class MetricSummary:
    signal: Signal
    unit: str
    value: float | None
    status: str  # ok | partial | no_data
    sample_count: int
    coverage: float
    digest: str
    reason: str | None = None


@dataclass(frozen=True)
class EndpointSummary:
    route: str
    requests: int
    errors: int
    p95_ms: float | None


@dataclass(frozen=True)
class TemplateCount:
    template_id: str
    severity: str
    count: int
    sample: str
    trace_ids: list[str]


@dataclass(frozen=True)
class SpanView:
    span_id: str
    parent_span_id: str | None
    service: str
    operation: str
    offset_ms: float
    duration_ms: float
    status: str


@dataclass(frozen=True)
class TraceView:
    trace_id: str
    start: datetime
    duration_ms: float
    status: str
    spans: list[SpanView]
    missing_parents: int


@dataclass(frozen=True)
class Quality:
    freshness_seconds: float | None
    coverage: float
    missing_streams: list[str]
    present_streams: list[str]
    last_event: dict[str, datetime] = field(default_factory=dict)


class _Row(NamedTuple):
    event_us: int
    series_id: str
    statistic: str
    value: float
    labels: dict[str, Any]
    bucket_le: float | None
    sample_id: str


def increase(points: Sequence[tuple[int, float]], start_us: int, end_us: int) -> float | None:
    """Counter increase over (start, end], tolerating resets. None if it cannot be computed."""
    inside = [p for p in points if start_us < p[0] <= end_us]
    before = [p for p in points if p[0] <= start_us]
    chain = [before[-1], *inside] if before else inside
    if len(chain) < 2:
        return None
    return sum(b - a if b >= a else b for (_, a), (_, b) in zip(chain, chain[1:], strict=False))


def histogram_quantile(q: float, buckets: Iterable[tuple[float, float]], total: float) -> float:
    """Linear interpolation inside cumulative buckets; saturates at the last finite bound."""
    rank, prev_le, prev_n = q * total, 0.0, 0.0
    for le, n in sorted(buckets):
        if n >= rank and n > prev_n:
            return prev_le + (le - prev_le) * (rank - prev_n) / (n - prev_n)
        prev_le, prev_n = le, max(n, prev_n)
    return prev_le


class TelemetryRepository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    @staticmethod
    def _visible(model: Any, scope: TelemetryScope) -> list[ColumnElement[bool]]:
        return [
            model.run_id == scope.run_id,
            model.environment == scope.environment,
            model.observed_us <= to_us(scope.as_of),
        ]

    def _metric_rows(
        self, scope: TelemetryScope, service: str, metric: str, start_us: int, end_us: int
    ) -> list[_Row]:
        t = m.MetricSample
        q = (
            select(t.event_us, t.series_id, t.statistic, t.value, t.labels, t.bucket_le, t.sample_id)
            .where(
                *self._visible(t, scope), t.service == service, t.metric == metric,
                t.event_us >= start_us, t.event_us <= end_us,
            )
            .order_by(t.event_us)
        )  # fmt: skip
        with self.engine.connect() as c:
            return [_Row(*r) for r in c.execute(q)]

    def summary(
        self, scope: TelemetryScope, service: str, signal: Signal, start: datetime, end: datetime
    ) -> MetricSummary:
        d = SIGNALS[signal]
        a, b = to_us(start), to_us(end)
        rows = self._metric_rows(scope, service, d.metric, a - 2 * SCRAPE_SECONDS * 1_000_000, b)
        times = {r.event_us for r in rows if a < r.event_us <= b}
        expected = max(1, math.floor((b - a) / 1e6 / SCRAPE_SECONDS))
        coverage = round(min(1.0, len(times) / expected), 3)
        digest = hashlib.sha256("|".join(r.sample_id for r in rows).encode()).hexdigest()

        def done(value: float | None, count: int, reason: str | None = None) -> MetricSummary:
            if value is None or not times:
                status, value = "no_data", None
            else:
                status = "ok" if coverage >= OK_COVERAGE else "partial"
            return MetricSummary(signal, d.unit, value, status, count, coverage, digest, reason)

        if d.aggregation == "mean":
            seen = [r.value for r in rows if a < r.event_us <= b]
            return done(round(sum(seen) / len(seen), 5) if seen else None, len(seen))
        series: dict[tuple[str, str], list[tuple[int, float]]] = defaultdict(list)
        labels: dict[str, _Row] = {}
        for r in rows:
            series[r.series_id, r.statistic].append((r.event_us, r.value))
            labels[r.series_id] = r
        inc = {k[0]: v for k, pts in series.items() if (v := increase(pts, a, b)) is not None}
        if not inc or not times:
            return done(None, 0, "no_samples")
        if d.aggregation in ("p95", "p50"):
            q = 0.95 if d.aggregation == "p95" else 0.5
            total = sum(v for k, v in inc.items() if labels[k].statistic == "count")
            if total <= 0:
                return done(None, 0, "no_requests")
            buckets: dict[float, float] = defaultdict(float)
            for k, v in inc.items():
                if (le := labels[k].bucket_le) is not None:
                    buckets[le] += v
            if not buckets:
                return done(None, 0, "no_buckets")
            return done(round(histogram_quantile(q, buckets.items(), total) * 1000, 3), int(total))
        total = sum(inc.values())
        if d.aggregation == "rate":
            pts = sorted({r.event_us for r in rows if r.event_us <= b})
            first = max([p for p in pts if p <= a], default=pts[0])
            seconds = (pts[-1] - max(first, a)) / 1e6
            if seconds <= 0:
                return done(None, 0, "no_samples")
            return done(round(total / seconds, 4), int(total))
        if total <= 0:
            return done(None, 0, "no_requests")
        errors = sum(
            v for k, v in inc.items() if str(labels[k].labels.get("status")).startswith("5")
        )
        return done(round(errors / total, 5), int(total))

    def series(
        self,
        scope: TelemetryScope,
        service: str,
        signal: Signal,
        start: datetime,
        end: datetime,
        step_seconds: int = 60,
        max_points: int = 60,
    ) -> list[tuple[datetime, MetricSummary]]:
        out: list[tuple[datetime, MetricSummary]] = []
        step = timedelta(seconds=max(SCRAPE_SECONDS, step_seconds))
        t = start
        while t < end and len(out) < max_points:
            out.append((t, self.summary(scope, service, signal, t, min(t + step, end))))
            t += step
        return out

    def endpoints(
        self, scope: TelemetryScope, service: str, start: datetime, end: datetime
    ) -> list[EndpointSummary]:
        """Requests, 5xx answers and p95 of every route that was called in (start, end]."""
        requests: dict[str, float] = defaultdict(float)
        errors: dict[str, float] = defaultdict(float)
        for labels, _, _, n in self._increases(scope, service, "http_requests_total", start, end):
            if route := labels.get("route"):
                requests[route] += n
                if str(labels.get("status")).startswith("5"):
                    errors[route] += n
        totals: dict[str, float] = defaultdict(float)
        buckets: dict[str, dict[float, float]] = defaultdict(lambda: defaultdict(float))
        metric = "http_request_duration_seconds"
        for labels, statistic, le, n in self._increases(scope, service, metric, start, end):
            if route := labels.get("route"):
                if le is not None:
                    buckets[route][le] += n
                elif statistic == "count":
                    totals[route] += n

        def p95(route: str) -> float | None:
            if totals[route] <= 0 or not buckets[route]:
                return None
            return round(histogram_quantile(0.95, buckets[route].items(), totals[route]) * 1000, 3)

        return [
            EndpointSummary(route, round(n), round(errors[route]), p95(route))
            for route, n in sorted(requests.items())
            if n > 0
        ]

    def _increases(
        self, scope: TelemetryScope, service: str, metric: str, start: datetime, end: datetime
    ) -> list[tuple[dict[str, Any], str, float | None, float]]:
        """Labels, statistic, bucket and counter increase of each series, computed in the database.

        Unlike ``increase``, a series that appears while others are already recorded counts from
        zero: the first error of a route is what creates its series.
        """
        t = m.MetricSample
        a, b = to_us(start), to_us(end)
        previous = func.lag(t.value).over(
            partition_by=(t.series_id, t.statistic), order_by=t.event_us
        )
        rows = (
            select(
                t.series_id, t.statistic, t.labels, t.bucket_le, t.event_us, t.value,
                previous.label("previous"), func.min(t.event_us).over().label("first_us"),
            )
            .where(
                *self._visible(t, scope), t.service == service, t.metric == metric,
                t.event_us >= a - 2 * SCRAPE_SECONDS * 1_000_000, t.event_us <= b,
            )
            .subquery()
        )  # fmt: skip
        r = rows.c
        step = case(
            (r.previous.is_(None) & (r.event_us == r.first_us), 0.0),
            (r.previous.is_(None) | (r.value < r.previous), r.value),
            else_=r.value - r.previous,
        )
        q = (
            select(r.labels, r.statistic, r.bucket_le, func.sum(step))
            .where(r.event_us > a)
            .group_by(r.series_id, r.statistic, r.labels, r.bucket_le)
        )
        with self.engine.connect() as c:
            return [(x[0], x[1], x[2], x[3]) for x in c.execute(q)]

    def log_templates(
        self,
        scope: TelemetryScope,
        service: str,
        start: datetime,
        end: datetime,
        severities: Sequence[str] | None = None,
        limit: int = 10,
    ) -> list[TemplateCount]:
        t = m.Log
        where = [
            *self._visible(t, scope), t.service == service,
            t.event_us >= to_us(start), t.event_us < to_us(end),
        ]  # fmt: skip
        if severities:
            where.append(t.severity.in_(list(severities)))
        n = func.count().label("n")
        out = []
        with self.engine.connect() as c:
            groups = c.execute(
                select(t.template_id, t.severity, n)
                .where(*where)
                .group_by(t.template_id, t.severity)
                .order_by(n.desc(), t.template_id)
                .limit(limit)
            ).all()
            for template, severity, count in groups:
                rows = c.execute(
                    select(t.message, t.trace_id)
                    .where(*where, t.template_id == template, t.severity == severity)
                    .order_by(t.event_us, t.event_id)
                    .limit(3)
                ).all()
                out.append(
                    TemplateCount(
                        template, severity, count, rows[0][0][:300], [r[1] for r in rows if r[1]]
                    )
                )
        return out

    def traces(
        self, scope: TelemetryScope, service: str, start: datetime, end: datetime, limit: int = 5
    ) -> list[TraceView]:
        """Slowest traces that touch ``service``; the selection rule is fixed and disclosed."""
        t = m.SpanRow
        with self.engine.connect() as c:
            slowest = (
                select(t.trace_id, func.max(t.end_us - t.start_us).label("d"))
                .where(
                    *self._visible(t, scope), t.service == service,
                    t.start_us >= to_us(start), t.start_us < to_us(end),
                )
                .group_by(t.trace_id)
                .order_by(func.max(t.end_us - t.start_us).desc(), t.trace_id)
                .limit(limit)
            )  # fmt: skip
            ids = [r[0] for r in c.execute(slowest)]
            return [v for i in ids if (v := self._trace(c, scope, i))]

    def _trace(self, conn: Any, scope: TelemetryScope, trace_id: str) -> TraceView | None:
        t = m.SpanRow
        rows = conn.execute(
            select(t).where(*self._visible(t, scope), t.trace_id == trace_id).order_by(t.start_us)
        ).all()
        if not rows:
            return None
        ids, t0 = {r.span_id for r in rows}, rows[0].start_us
        return TraceView(
            trace_id=trace_id,
            start=from_us(t0),
            duration_ms=max(r.end_us - r.start_us for r in rows) / 1000,
            status="error" if any(r.status == "error" for r in rows) else "ok",
            spans=[
                SpanView(
                    r.span_id, r.parent_span_id, r.service, r.operation,
                    (r.start_us - t0) / 1000, (r.end_us - r.start_us) / 1000, r.status,
                )
                for r in rows
            ],
            missing_parents=sum(1 for r in rows if r.parent_span_id and r.parent_span_id not in ids),
        )  # fmt: skip

    def changes(
        self, scope: TelemetryScope, service: str, start: datetime, end: datetime, limit: int = 20
    ) -> list[Any]:
        t = m.ChangeEventRow
        q = (
            select(t)
            .where(
                *self._visible(t, scope), t.service == service,
                t.event_us >= to_us(start), t.event_us <= to_us(end),
            )
            .order_by(t.event_us.desc())
            .limit(limit)
        )  # fmt: skip
        with self.engine.connect() as c:
            return list(c.execute(q).all())

    def quality(
        self, scope: TelemetryScope, service: ServiceEntry, start: datetime, end: datetime
    ) -> Quality:
        t = m.MetricSample
        a, b = to_us(start), to_us(end)
        q = (
            select(t.metric, func.max(t.event_us), func.count(t.event_us.distinct()))
            .where(*self._visible(t, scope), t.service == service.id, t.event_us <= b)
            .group_by(t.metric)
        )
        inside = (
            select(t.metric, func.count(t.event_us.distinct()))
            .where(
                *self._visible(t, scope), t.service == service.id, t.event_us > a, t.event_us <= b
            )
            .group_by(t.metric)
        )
        with self.engine.connect() as c:
            last = {r[0]: r[1] for r in c.execute(q)}
            seen = {r[0]: r[1] for r in c.execute(inside)}
        expected = max(1, math.floor((b - a) / 1e6 / SCRAPE_SECONDS))
        wanted = service.expected_metrics
        ratios = [min(1.0, seen.get(x, 0) / expected) for x in wanted]
        newest = max(last.values(), default=None)
        return Quality(
            freshness_seconds=None if newest is None else max(0.0, (b - newest) / 1e6),
            coverage=round(sum(ratios) / len(ratios), 3) if ratios else 0.0,
            missing_streams=[x for x in wanted if x not in seen],
            present_streams=[x for x in wanted if x in seen],
            last_event={k: from_us(v) for k, v in last.items()},
        )

    def run_bounds(self, run_id: str) -> tuple[datetime, datetime] | None:
        with self.engine.connect() as c:
            row = c.execute(
                select(m.IngestionRun.start_us, m.IngestionRun.end_us).where(
                    m.IngestionRun.run_id == run_id
                )
            ).first()
        if row is None or row[0] is None or row[1] is None:
            return None
        return from_us(row[0]), from_us(row[1])
