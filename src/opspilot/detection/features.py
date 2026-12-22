"""One row per service and closed window. Longer-horizon features use earlier windows only."""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta

from opspilot.catalog import Catalog
from opspilot.ingestion.templates import UNKNOWN
from opspilot.telemetry.repository import Signal, TelemetryRepository, TelemetryScope

FEATURE_VERSION = "features-1"
_DIRECT: dict[str, Signal] = {
    "requests_per_second": Signal.REQUEST_RATE,
    "error_rate": Signal.ERROR_RATE,
    "p95_ms": Signal.LATENCY_P95,
    "p50_ms": Signal.LATENCY_P50,
    "dependency_error_rate": Signal.DEPENDENCY_ERROR_RATE,
    "dependency_p95_ms": Signal.DEPENDENCY_LATENCY,
    "pool_wait_p95_ms": Signal.POOL_WAIT,
    "query_p95_ms": Signal.QUERY_DURATION,
    "queue_p95_ms": Signal.QUEUE_DELAY,
}
_LINK: dict[str, Signal] = {
    "link_utilization": Signal.LINK_UTILIZATION,
    "link_packet_loss": Signal.LINK_PACKET_LOSS,
    "link_latency_ms": Signal.LINK_LATENCY,
}
FEATURE_MANIFEST: dict[str, str] = {
    "request_count": "requests",
    "requests_per_second": "rps",
    "error_rate": "ratio",
    "p95_ms": "ms",
    "p50_ms": "ms",
    "dependency_error_rate": "ratio",
    "dependency_p95_ms": "ms",
    "pool_wait_p95_ms": "ms (simulated in the lab)",
    "query_p95_ms": "ms (simulated in the lab)",
    "queue_p95_ms": "ms",
    "error_template_count": "log records with severity ERROR or CRITICAL",
    "novel_template_fraction": "ratio of records without a known template",
    "change_age_seconds": "seconds since the latest visible change event",
    "latency_delta_ms": "p95 minus the median p95 of up to 5 earlier windows",
    "coverage": "ratio of expected scrapes",
    "freshness_seconds": "age of the newest metric sample at window end",
}


@dataclass(frozen=True)
class FeatureRow:
    run_id: str
    service: str
    start: datetime
    end: datetime
    features: dict[str, float | None]

    def get(self, name: str) -> float | None:
        return self.features.get(name)


def compute_window(
    repo: TelemetryRepository,
    catalog: Catalog,
    run_id: str,
    service: str,
    start: datetime,
    end: datetime,
    lateness_seconds: int = 15,
    history: list[FeatureRow] | None = None,
    as_of: datetime | None = None,
) -> FeatureRow:
    """Compute features as they were knowable when the window closed, or at a later `as_of`."""
    scope = TelemetryScope(
        run_id=run_id,
        environment=catalog.environment,
        as_of=as_of or end + timedelta(seconds=lateness_seconds),
    )
    entry = catalog.service(service)
    f: dict[str, float | None] = {}
    for name, signal in _DIRECT.items():
        f[name] = repo.summary(scope, service, signal, start, end).value
    if "link_utilization_ratio" in entry.expected_metrics:  # network catalogs only
        for name, signal in _LINK.items():
            f[name] = repo.summary(scope, service, signal, start, end).value
    rate = repo.summary(scope, service, Signal.REQUEST_RATE, start, end)
    f["request_count"] = float(rate.sample_count) if rate.value is not None else None
    logs = repo.log_templates(scope, service, start, end, limit=50)
    total = sum(x.count for x in logs)
    f["error_template_count"] = float(
        sum(x.count for x in logs if x.severity in ("ERROR", "CRITICAL"))
    )
    f["novel_template_fraction"] = (
        sum(x.count for x in logs if x.template_id == UNKNOWN) / total if total else None
    )
    changes = repo.changes(scope, service, start - timedelta(hours=1), end, limit=1)
    f["change_age_seconds"] = (end.timestamp() - changes[0].event_us / 1e6) if changes else None
    q = repo.quality(scope, entry, start, end)
    f["coverage"], f["freshness_seconds"] = q.coverage, q.freshness_seconds
    past = [v for r in (history or [])[-5:] if (v := r.get("p95_ms")) is not None]
    p95 = f["p95_ms"]
    f["latency_delta_ms"] = p95 - statistics.median(past) if p95 is not None and past else None
    return FeatureRow(run_id, service, start, end, f)
