"""Collects canonical records and Prometheus registries for one lab session."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

from opspilot.schemas.telemetry import METRICS

BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.15, 0.2, 0.3, 0.5, 0.75, 1, 1.5, 2, 3, 5)
ROUTES = {"gateway": "/orders", "orders": "/orders", "payments": "/authorize"}
DEPENDENCY = {"gateway": "orders", "orders": "payments"}
STATUSES = ("200", "500", "502", "503", "504")
ENVIRONMENT = "local-demo"


def stamp(epoch: float) -> str:
    return (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=epoch)).strftime(
        "%Y-%m-%dT%H:%M:%S.%fZ"
    )


class ServiceMetrics:
    def __init__(self, service: str) -> None:
        self.service = service
        self.registry = CollectorRegistry()
        r: dict[str, Any] = {"registry": self.registry}
        route, dep = ROUTES[service], DEPENDENCY.get(service)
        self.requests = Counter(
            "http_requests_total", "Requests", ["service", "route", "status"], **r
        )
        for s in STATUSES:
            self.requests.labels(service, route, s)
        self.duration = Histogram(
            "http_request_duration_seconds", "Latency", ["service", "route"], buckets=BUCKETS, **r
        )
        self.duration.labels(service, route)
        if dep:
            self.dep_requests = Counter(
                "dependency_requests_total", "Calls", ["service", "dependency", "status"], **r
            )
            for s in STATUSES:
                self.dep_requests.labels(service, dep, s)
            self.dep_duration = Histogram(
                "dependency_request_duration_seconds",
                "Dependency latency",
                ["service", "dependency"],
                buckets=BUCKETS,
                **r,
            )
            self.dep_duration.labels(service, dep)
        self.stage: dict[str, Histogram] = {}
        if service == "orders":
            for name in (
                "db_pool_wait_seconds",
                "db_query_duration_seconds",
                "queue_delay_seconds",
            ):
                h = Histogram(name, "Simulated stage", ["service"], buckets=BUCKETS, **r)
                h.labels(service)
                self.stage[name] = h
        self.rss = Gauge("process_resident_memory_bytes", "RSS", ["service"], **r)

    def observe_request(self, status: int, seconds: float) -> None:
        route = ROUTES[self.service]
        self.requests.labels(self.service, route, str(status)).inc()
        self.duration.labels(self.service, route).observe(seconds)

    def observe_dependency(self, status: int, seconds: float) -> None:
        dep = DEPENDENCY[self.service]
        self.dep_requests.labels(self.service, dep, str(status)).inc()
        self.dep_duration.labels(self.service, dep).observe(seconds)

    def observe_stage(self, metric: str, seconds: float) -> None:
        self.stage[metric].labels(self.service).observe(seconds)


class Recorder:
    def __init__(self, run_id: str, rng: random.Random) -> None:
        self.run_id, self.rng = run_id, rng
        self.logs: list[dict[str, Any]] = []
        self.spans: list[dict[str, Any]] = []
        self.metrics: list[dict[str, Any]] = []
        self.changes: list[dict[str, Any]] = []
        self.services = {s: ServiceMetrics(s) for s in ROUTES}

    def _base(self, service: str, observed: float) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "service": service,
            "environment": ENVIRONMENT,
            "observed_at": stamp(observed),
            "source_kind": "synthetic_lab",
        }

    def log(
        self,
        service: str,
        at: float,
        severity: str,
        code: str | None,
        message: str,
        trace_id: str | None,
        **attributes: Any,
    ) -> None:
        delay = 0.2 + self.rng.random() + (8 if self.rng.random() < 0.01 else 0)
        self.logs.append(
            {
                **self._base(service, at + delay),
                "event_id": f"log-{len(self.logs) + 1:06d}",
                "event_time": stamp(at),
                "severity": severity,
                "event_code": code,
                "message": message,
                "trace_id": trace_id,
                "attributes": {k: str(v) for k, v in attributes.items()},
            }
        )

    def span(
        self,
        service: str,
        trace_id: str,
        span_id: str,
        parent: str | None,
        operation: str,
        start: float,
        end: float,
        ok: bool = True,
        **attributes: Any,
    ) -> None:
        self.spans.append(
            {
                **self._base(service, end + 0.5),
                "trace_id": trace_id,
                "span_id": span_id,
                "parent_span_id": parent,
                "operation": operation,
                "start_time": stamp(start),
                "end_time": stamp(max(start, end)),
                "status": "ok" if ok else "error",
                "attributes": {k: str(v) for k, v in attributes.items()},
            }
        )

    def change(self, service: str, at: float, version: str, summary: str) -> None:
        self.changes.append(
            {
                **self._base(service, at + 1),
                "change_id": f"chg-{len(self.changes) + 1:04d}",
                "event_time": stamp(at),
                "version": version,
                "summary": summary,
            }
        )

    def scrape(self, at: float, skip: set[str] | None = None) -> None:
        for service, sm in self.services.items():
            if service in (skip or set()):
                continue
            sm.rss.labels(service).set(60e6 + 5e6 * self.rng.random())
            for family in sm.registry.collect():
                for s in family.samples:
                    self._sample(service, at, s.name, dict(s.labels), s.value)

    def _sample(self, service: str, at: float, name: str, labels: dict[str, str], v: float) -> None:
        if name.endswith("_created"):
            return
        labels.pop("service", None)
        metric, statistic, le = name, "", labels.pop("le", None)
        if name in METRICS:
            statistic = METRICS[name].kind
        else:
            for suffix in ("bucket", "count", "sum"):
                if name.endswith("_" + suffix):
                    metric, statistic = name[: -len(suffix) - 1], suffix
        if le == "+Inf":
            return  # identical to the count sample
        self.metrics.append(
            {
                **self._base(service, at + 0.5),
                "sample_id": f"m-{len(self.metrics) + 1:07d}",
                "event_time": stamp(at),
                "metric": metric,
                "statistic": statistic,
                "unit": METRICS[metric].unit,
                "value": float(v),
                "labels": labels,
                "bucket_le": float(le) if le else None,
            }
        )
