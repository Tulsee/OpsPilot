"""Tool bodies. All arithmetic happens here, never in the language model."""

from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Any, Literal

from pydantic import Field

from opspilot.catalog import Catalog
from opspilot.knowledge.index import KnowledgeIndex
from opspilot.schemas.common import ServiceName, StrictModel, UtcDatetime
from opspilot.schemas.evidence import EvidenceDraft
from opspilot.telemetry.repository import Signal, SpanView, TelemetryRepository, TraceView
from opspilot.timeutil import from_us, iso, to_us
from opspilot.tools.config import AgentConfig
from opspilot.tools.scope import InvestigationScope, visible_alerts


class ToolRejected(ValueError):
    """Raised with a short reason code when a request violates the scope."""


class _Interval(StrictModel):
    service: ServiceName
    start: UtcDatetime | None = None
    end: UtcDatetime | None = None


class NoArgs(StrictModel):
    pass


class ServiceArgs(StrictModel):
    service: ServiceName


class MetricArgs(_Interval):
    metric: Signal


class SeriesArgs(MetricArgs):
    step_seconds: Annotated[int, Field(ge=15, le=300)] = 60


class CompareArgs(_Interval):
    metrics: Annotated[list[Signal], Field(min_length=1, max_length=8)]


class LogArgs(_Interval):
    severity: Literal["INFO", "WARN", "ERROR"] | None = None


class TraceArgs(_Interval):
    limit: Annotated[int, Field(ge=1, le=10)] = 5


class RunbookArgs(StrictModel):
    query: Annotated[str, Field(min_length=3, max_length=500)]
    service: ServiceName | None = None


@dataclass
class ToolContext:
    repo: TelemetryRepository
    catalog: Catalog
    index: KnowledgeIndex | None
    cfg: AgentConfig
    scope: InvestigationScope

    def interval(self, a: _Interval) -> tuple[Any, Any]:
        s = self.scope
        if a.service not in s.services:
            raise ToolRejected("service_out_of_scope")
        start, end = a.start or s.window_start, a.end or s.window_end
        if start >= end:
            raise ToolRejected("invalid_interval")
        if end > s.as_of:
            raise ToolRejected("interval_after_cutoff")
        if end - start > timedelta(seconds=self.cfg.max_interval_seconds):
            raise ToolRejected("interval_too_long")
        return start, end

    def expects(self, service: str, signal: Signal) -> bool:
        """Whether this service emits the stream at all (payments has no pool, for example)."""
        from opspilot.telemetry.repository import SIGNALS

        metric = SIGNALS[signal].metric
        expected = self.catalog.service(service).expected_metrics
        if metric == "dependency_requests_total":
            # exported together with the call time, also for services outside the catalog
            return "dependency_request_duration_seconds" in expected
        return metric in expected


def _compare(ctx: ToolContext, service: str, signal: Signal, start: Any, end: Any) -> EvidenceDraft:
    s = ctx.scope
    now = ctx.repo.summary(s.telemetry, service, signal, start, end)
    base = ctx.repo.summary(s.telemetry, service, signal, s.baseline_start, s.baseline_end)
    state = ctx.cfg.state(signal, now.value, base.value)
    both = now.value is not None and base.value is not None
    facts: dict[str, Any] = {
        "metric": signal.value,
        "unit": now.unit,
        "value": now.value,
        "baseline": base.value,
        "baseline_reference": "pre_incident_window",
        "delta": round(now.value - base.value, 4) if both else None,  # type: ignore[operator]
        "ratio": round(now.value / base.value, 2) if both and base.value else None,  # type: ignore[operator]
        "state": state,
        "sample_count": now.sample_count,
        "baseline_sample_count": base.sample_count,
        "coverage": now.coverage,
        "reason": now.reason,
        "source_digest": now.digest,
    }
    if signal in (Signal.DEPENDENCY_LATENCY, Signal.DEPENDENCY_ERROR_RATE):
        facts["dependency"] = next(iter(ctx.catalog.dependencies(service)), None)
    if not ctx.expects(service, signal):
        facts |= {"state": "not_applicable", "reason": "service_does_not_emit_metric"}
    return EvidenceDraft(
        kind="metric_comparison", source="metrics", query_id="metric_comparison_v1",
        service=service, window_start=start, window_end=end,
        status=now.status, facts=facts,  # type: ignore[arg-type]
    )  # fmt: skip


def get_metric_summary(ctx: ToolContext, a: MetricArgs) -> list[EvidenceDraft]:
    return [_compare(ctx, a.service, a.metric, *ctx.interval(a))]


def compare_signals(ctx: ToolContext, a: CompareArgs) -> list[EvidenceDraft]:
    """One record per signal. Co-movement is a clue and is not proof of cause."""
    start, end = ctx.interval(a)
    wanted = [x for x in dict.fromkeys(a.metrics) if ctx.expects(a.service, x)]
    return [_compare(ctx, a.service, x, start, end) for x in wanted or a.metrics[:1]]


def get_metric_series(ctx: ToolContext, a: SeriesArgs) -> list[EvidenceDraft]:
    start, end = ctx.interval(a)
    points = ctx.repo.series(
        ctx.scope.telemetry, a.service, a.metric, start, end, a.step_seconds, max_points=30
    )
    values = [p for _, p in points if p.value is not None]
    gaps = len(points) - len(values)
    return [
        EvidenceDraft(
            kind="metric_series", source="metrics", query_id="metric_series_v1",
            service=a.service, window_start=start, window_end=end,
            status="no_data" if not values else "partial" if gaps else "ok",
            facts={
                "metric": a.metric.value,
                "unit": points[0][1].unit if points else None,
                "step_seconds": a.step_seconds,
                "points": [[iso(t), p.value] for t, p in points],
                "gaps": gaps,
                "max": max((p.value for p in values if p.value is not None), default=None),
            },
        )
    ]  # fmt: skip


def get_log_summary(ctx: ToolContext, a: LogArgs) -> list[EvidenceDraft]:
    start, end = ctx.interval(a)
    s = ctx.scope
    severities = [a.severity] if a.severity else ["WARN", "ERROR", "CRITICAL"]
    now = ctx.repo.log_templates(s.telemetry, a.service, start, end, severities, limit=8)
    base = {
        t.template_id: t.count
        for t in ctx.repo.log_templates(
            s.telemetry, a.service, s.baseline_start, s.baseline_end, severities, limit=50
        )
    }
    anything = ctx.repo.log_templates(s.telemetry, a.service, start, end, limit=1)
    return [
        EvidenceDraft(
            kind="log_templates", source="logs", query_id="log_templates_v1", service=a.service,
            window_start=start, window_end=end, status="ok" if anything else "no_data",
            facts={
                "severities": severities,
                "templates": [
                    {
                        "template": t.template_id,
                        "severity": t.severity,
                        "count": t.count,
                        "baseline_count": base.get(t.template_id, 0),
                        "novel": base.get(t.template_id, 0) == 0,
                        "sample": t.sample,
                        "trace_ids": t.trace_ids,
                    }
                    for t in now
                ],
                "window_seconds": round((end - start).total_seconds()),
                "baseline_seconds": round((s.baseline_end - s.baseline_start).total_seconds()),
            },
        )
    ]  # fmt: skip


def exclusive_ms(trace: TraceView) -> dict[str, float]:
    """Time per span not covered by its children (union of child intervals)."""
    children: dict[str | None, list[SpanView]] = defaultdict(list)
    for sp in trace.spans:
        children[sp.parent_span_id].append(sp)
    out = {}
    for sp in trace.spans:
        covered, cursor = 0.0, sp.offset_ms
        for c in sorted(children[sp.span_id], key=lambda x: x.offset_ms):
            a = max(cursor, c.offset_ms)
            b = min(sp.offset_ms + sp.duration_ms, c.offset_ms + c.duration_ms)
            if b > a:
                covered, cursor = covered + b - a, b
        out[sp.span_id] = max(0.0, sp.duration_ms - covered)
    return out


def _stage(sp: SpanView) -> str:
    return sp.operation if not sp.operation.startswith("POST ") else f"{sp.service} {sp.operation}"


def _profile(traces: Sequence[TraceView]) -> dict[str, float]:
    totals: dict[str, list[float]] = defaultdict(list)
    for t in traces:
        own = exclusive_ms(t)
        stages: dict[str, float] = defaultdict(float)
        for sp in t.spans:
            stages[_stage(sp)] += own[sp.span_id]
        for k, v in stages.items():
            totals[k].append(v)
    return {k: round(statistics.median(v), 1) for k, v in totals.items()}


def get_trace_summary(ctx: ToolContext, a: TraceArgs) -> list[EvidenceDraft]:
    start, end = ctx.interval(a)
    s = ctx.scope
    slow = ctx.repo.traces(s.telemetry, a.service, start, end, a.limit)
    base = ctx.repo.traces(s.telemetry, a.service, s.baseline_start, s.baseline_end, a.limit)
    if not slow:
        return [
            EvidenceDraft(
                kind="trace_summary", source="traces", query_id="trace_summary_v1",
                service=a.service, window_start=start, window_end=end, status="no_data",
                facts={"traces": [], "dominant_operation": None},
            )
        ]  # fmt: skip
    profile, reference = _profile(slow), _profile(base)
    growth = {k: round(v - reference.get(k, 0.0), 1) for k, v in profile.items()}
    dominant = max(growth, key=lambda k: (growth[k], k))
    return [
        EvidenceDraft(
            kind="trace_summary", source="traces", query_id="trace_summary_v1", service=a.service,
            window_start=start, window_end=end,
            status="partial" if any(t.missing_parents for t in slow) else "ok",
            facts={
                "selection": f"{len(slow)} slowest sampled traces in the interval, compared with "
                f"the {len(base)} slowest from the baseline",
                "dominant_operation": dominant if growth[dominant] > 50 else None,
                "stage_exclusive_ms": profile,
                "baseline_stage_exclusive_ms": reference,
                "traces": [
                    {
                        "trace_id": t.trace_id,
                        "start": iso(t.start),
                        "duration_ms": round(t.duration_ms, 1),
                        "status": t.status,
                        "missing_parents": t.missing_parents,
                        "spans": [
                            [x.service, x.operation, round(x.offset_ms, 1), round(x.duration_ms, 1), x.status]
                            for x in t.spans[:12]
                        ],
                    }
                    for t in slow
                ],
            },
        )
    ]  # fmt: skip


def get_dependencies(ctx: ToolContext, a: ServiceArgs) -> list[EvidenceDraft]:
    if a.service not in ctx.scope.services:
        raise ToolRejected("service_out_of_scope")
    return [
        EvidenceDraft(
            kind="topology", source="catalog", query_id="topology_v1", service=a.service,
            facts={
                "topology_version": ctx.catalog.topology_version,
                "origin": "declared",
                "dependencies": ctx.catalog.dependencies(a.service),
                "dependents": ctx.catalog.dependents(a.service),
            },
        )
    ]  # fmt: skip


def get_recent_changes(ctx: ToolContext, a: _Interval) -> list[EvidenceDraft]:
    s = ctx.scope
    lookback = timedelta(seconds=ctx.cfg.change_lookback_seconds)
    if a.start is None and a.end is None:
        a = a.model_copy(update={"start": s.window_start - lookback, "end": s.window_end})
    start, end = ctx.interval(a)
    rows = ctx.repo.changes(s.telemetry, a.service, start, end, limit=5)
    return [
        EvidenceDraft(
            kind="change_events", source="changes", query_id="changes_v1", service=a.service,
            window_start=start, window_end=end,
            facts={
                "changes": [
                    {
                        "change_id": r.change_id,
                        "version": r.version,
                        "summary": r.summary,
                        "event_time": iso(from_us(r.event_us)),
                        "seconds_before_onset": round((to_us(s.window_start) - r.event_us) / 1e6),
                    }
                    for r in rows
                ],
                "note": "A change close to the onset is a clue, not proof of cause.",
            },
        )
    ]  # fmt: skip


def get_data_quality(ctx: ToolContext, a: _Interval) -> list[EvidenceDraft]:
    start, end = ctx.interval(a)
    s, entry = ctx.scope, ctx.catalog.service(a.service)
    now = ctx.repo.quality(s.telemetry, entry, start, end)
    base = ctx.repo.quality(s.telemetry, entry, s.baseline_start, s.baseline_end)
    recent = ctx.repo.quality(s.telemetry, entry, max(start, end - timedelta(seconds=60)), end)
    stopped = [x for x in recent.missing_streams if x in base.present_streams]
    status = "no_data" if not now.present_streams else "partial" if now.missing_streams else "ok"
    return [
        EvidenceDraft(
            kind="data_quality", source="ingestion", query_id="data_quality_v1", service=a.service,
            window_start=start, window_end=end, status=status,  # type: ignore[arg-type]
            facts={
                "freshness_seconds": now.freshness_seconds,
                "coverage": now.coverage,
                "stopped_streams": stopped,
                "never_seen_streams": [x for x in now.missing_streams if x not in base.present_streams],
                "present_streams": now.present_streams,
            },
        )
    ]  # fmt: skip


def get_incident_summary(ctx: ToolContext, _: NoArgs) -> list[EvidenceDraft]:
    s = ctx.scope
    alerts = visible_alerts(ctx.repo.engine, s.incident_id, to_us(s.as_of))
    return [
        EvidenceDraft(
            kind="incident_summary", source="alerts", query_id="incident_summary_v1",
            window_start=s.window_start, window_end=s.window_end,
            facts={
                "affected_services": s.affected,
                "alerts": [
                    {
                        "service": a.service,
                        "signal": a.signal,
                        "started": iso(from_us(a.start_us)),
                        "detector": a.detector_version,
                    }
                    for a in alerts[:12]
                ],
            },
        )
    ]  # fmt: skip


def retrieve_runbooks(ctx: ToolContext, a: RunbookArgs) -> list[EvidenceDraft]:
    if a.service and a.service not in ctx.scope.services:
        raise ToolRejected("service_out_of_scope")
    if ctx.index is None:
        raise RuntimeError("knowledge index unavailable")
    services = [a.service] if a.service else ctx.scope.affected
    r = ctx.index.search(a.query, services, ctx.scope.as_of)
    if r.index_version is None:
        raise RuntimeError("no active knowledge index")
    return [
        EvidenceDraft(
            kind="document", source="knowledge", query_id="hybrid_retrieval_v1",
            status="partial" if r.degraded else "ok",
            facts={
                "doc_id": h.doc_id,
                "title": h.title,
                "revision": h.revision,
                "section": h.section,
                "excerpt": h.text,
                "content_hash": h.content_hash,
                "chunk_id": h.chunk_id,
                "index_version": r.index_version,
                "source": h.source,
                "valid_from": h.valid_from,
                "valid_until": h.valid_until,
                "query": a.query,
                "rank": h.rank,
                "rrf_score": h.score,
                "sparse_rank": h.sparse_rank,
                "dense_rank": h.dense_rank,
                "degraded": r.degraded,
            },
        )
        for h in r.hits
    ]  # fmt: skip


ToolFunction = Callable[[ToolContext, Any], list[EvidenceDraft]]
FUNCTIONS: dict[str, tuple[type[StrictModel], ToolFunction]] = {
    "get_incident_summary": (NoArgs, get_incident_summary),
    "get_metric_summary": (MetricArgs, get_metric_summary),
    "get_metric_series": (SeriesArgs, get_metric_series),
    "get_log_summary": (LogArgs, get_log_summary),
    "get_trace_summary": (TraceArgs, get_trace_summary),
    "get_dependencies": (ServiceArgs, get_dependencies),
    "get_recent_changes": (_Interval, get_recent_changes),
    "retrieve_runbooks": (RunbookArgs, retrieve_runbooks),
    "compare_signals": (CompareArgs, compare_signals),
    "get_data_quality": (_Interval, get_data_quality),
}
