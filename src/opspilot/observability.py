"""OpsPilot's own metrics. Labels are low-cardinality: no incident, trace or query text."""

from __future__ import annotations

from collections.abc import Iterator

import psutil
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, Metric

_LATENCY = (0.005, 0.02, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 180)


class _Process:
    """The library's own process collector only works on Linux."""

    def collect(self) -> Iterator[Metric]:
        p = psutil.Process()
        cpu = p.cpu_times()
        yield CounterMetricFamily(
            "opspilot_process_cpu_seconds", "CPU time used", value=cpu.user + cpu.system
        )
        yield GaugeMetricFamily(
            "opspilot_process_resident_memory_bytes", "Resident memory", value=p.memory_info().rss
        )


class _Metrics:
    def __init__(self) -> None:
        r = self.registry = CollectorRegistry()
        r.register(_Process())  # type: ignore[arg-type]
        self.records = Counter("opspilot_ingested_records", "Stored records", registry=r)
        self.rejected = Counter("opspilot_rejected_records", "Quarantined records", registry=r)
        self.source_up = Gauge("opspilot_metric_source_up", "Live source reachable", registry=r)
        self.windows = Counter("opspilot_detector_windows", "Feature windows processed", registry=r)
        self.investigations = Counter(
            "opspilot_investigations", "Finished runs", ["status", "disposition"], registry=r
        )
        self.queue_depth = Gauge("opspilot_jobs_queued", "Jobs waiting", registry=r)
        self.queue_wait = Histogram(
            "opspilot_job_wait_seconds", "Queue wait", buckets=_LATENCY, registry=r
        )
        self.steps = Histogram(
            "opspilot_step_seconds", "Graph step duration", ["step"], buckets=_LATENCY, registry=r
        )
        self.tool_calls = Counter(
            "opspilot_tool_calls", "Tool calls", ["tool", "status"], registry=r
        )
        self.model_seconds = Histogram(
            "opspilot_model_seconds", "Model latency", buckets=_LATENCY, registry=r
        )
        self.model_parse_failures = Counter(
            "opspilot_model_parse_failures", "Invalid output", registry=r
        )
        self.evidence_issues = Counter(
            "opspilot_evidence_issues", "Verifier issues", ["kind"], registry=r
        )
        self.reviews = Counter("opspilot_reviews", "Review decisions", ["decision"], registry=r)
        self.alerts = Counter(
            "opspilot_alerts", "Alerts raised", ["signal", "severity"], registry=r
        )
        self.detector_seconds = Histogram(
            "opspilot_detector_seconds",
            "Rule evaluation of one window",
            buckets=_LATENCY,
            registry=r,
        )
        self.source_lag = Gauge(
            "opspilot_source_lag_seconds",
            "Age of the newest live sample at the last poll",
            registry=r,
        )
        self.retrieval_seconds = Histogram(
            "opspilot_retrieval_seconds", "Runbook search", ["mode"], buckets=_LATENCY, registry=r
        )
        self.retrieval_candidates = Histogram(
            "opspilot_retrieval_candidates", "Eligible chunks", buckets=(0, 5, 10, 25, 50, 100, 250),
            registry=r,
        )  # fmt: skip
        self.rerank_seconds = Histogram(
            "opspilot_rerank_seconds", "Reranker latency", buckets=_LATENCY, registry=r
        )
        self.cache_hits = Counter("opspilot_tool_cache_hits", "Repeated calls answered from storage", registry=r)  # fmt: skip
        self.budget_exhausted = Counter(
            "opspilot_budget_exhausted", "Hard limits reached", ["budget"], registry=r
        )
        self.model_tokens = Counter(
            "opspilot_model_tokens", "Tokens reported by the runtime", ["kind"], registry=r
        )
        self.http = Histogram(
            "opspilot_http_seconds",
            "API latency",
            ["method", "route", "status"],
            buckets=_LATENCY,
            registry=r,
        )


METRICS = _Metrics()
