import math

import pytest
from pydantic import ValidationError

from opspilot.catalog import load_catalog
from opspilot.schemas.telemetry import LogRecord, MetricSample, Span

BASE = {
    "run_id": "run-9a41",
    "event_time": "2026-12-01T10:06:00Z",
    "observed_at": "2026-12-01T10:06:01Z",
    "service": "orders",
    "environment": "local-demo",
    "source_kind": "synthetic_lab",
}


def metric(**kw):
    return MetricSample(
        **{
            **BASE,
            "sample_id": "m-1",
            "metric": "http_requests_total",
            "statistic": "counter",
            "unit": "requests",
            "value": 3,
            "labels": {"route": "/orders", "status": "200"},
            **kw,
        }
    )


def span(**kw):
    return Span(
        **{
            **{k: v for k, v in BASE.items() if k != "event_time"},
            "trace_id": "a" * 32,
            "span_id": "b" * 16,
            "operation": "db.query",
            "start_time": "2026-12-01T10:06:00Z",
            "end_time": "2026-12-01T10:06:01Z",
            "status": "ok",
            **kw,
        }
    )


def test_valid_records_normalise_to_utc():
    log = LogRecord(
        **{**BASE, "event_time": "2026-12-01T15:51:00+05:45"},
        event_id="l1",
        severity="ERROR",
        message="x",
    )
    assert log.event_time.isoformat() == "2026-12-01T10:06:00+00:00"
    assert span().duration_ms == 1000


@pytest.mark.parametrize(
    "bad",
    [
        {"event_time": "2026-12-01T10:06:00"},  # naive
        {"value": math.nan},
        {"value": math.inf},
        {"unit": "ms"},
        {"metric": "made_up_metric"},
        {"service": "x" * 65},
        {"service": "orders; drop table"},
        {"statistic": "bucket"},  # not a histogram
        {"surprise": 1},
        {"value": -1},
    ],
)
def test_invalid_metric_rejected(bad):
    with pytest.raises(ValidationError):
        metric(**bad)


def test_histogram_bucket_requires_boundary():
    h = {"metric": "db_pool_wait_seconds", "unit": "seconds", "statistic": "bucket", "labels": {}}
    with pytest.raises(ValidationError):
        metric(**h)
    assert metric(**h, bucket_le=0.5).bucket_le == 0.5


def test_series_identity_ignores_time_and_value():
    assert metric().series_id == metric(value=9, sample_id="m-2").series_id
    assert metric().series_id != metric(labels={"route": "/orders", "status": "500"}).series_id


def test_negative_span_duration_rejected():
    with pytest.raises(ValidationError):
        span(end_time="2026-12-01T10:05:00Z")


def test_catalog_neighbours_and_unknown_service():
    cat = load_catalog("configs/services.yaml")
    assert cat.dependencies("orders") == ["payments"]
    assert cat.dependents("orders") == ["gateway"]
    assert cat.downstream_depth("payments") > cat.downstream_depth("gateway")
    with pytest.raises(KeyError):
        cat.service("nope")
