import random
from datetime import timedelta

import pytest

from opspilot.detection.config import load_detection_config
from opspilot.detection.features import FeatureRow
from opspilot.detection.isolation_forest import IsolationForestDetector
from opspilot.detection.robust import RobustDetector
from opspilot.detection.rules import RuleDetector
from opspilot.timeutil import parse_iso

T0 = parse_iso("2026-12-01T10:00:00Z")
HEALTHY = {
    "request_count": 120.0, "requests_per_second": 2.0, "error_rate": 0.0, "p95_ms": 140.0,
    "p50_ms": 80.0, "dependency_p95_ms": 90.0, "dependency_error_rate": 0.0,
    "pool_wait_p95_ms": 11.0, "query_p95_ms": 27.0, "queue_p95_ms": 6.0,
    "error_template_count": 0.0, "coverage": 1.0, "freshness_seconds": 5.0,
}  # fmt: skip


def row(i=0, service="orders", **kw):
    a = T0 + timedelta(minutes=i)
    return FeatureRow("r1", service, a, a + timedelta(minutes=1), {**HEALTHY, **kw})


@pytest.fixture(scope="module")
def cfg():
    return load_detection_config("configs/detection.yaml")


def signals(findings):
    return {f.signal for f in findings}


def test_rules_ignore_healthy_and_healthy_burst(cfg):
    d = RuleDetector(cfg)
    assert d.detect(row()) == []
    assert d.detect(row(requests_per_second=4.4, request_count=264.0)) == []


def test_latency_rule_needs_both_absolute_and_relative_breach(cfg):
    d = RuleDetector(cfg)
    assert signals(d.detect(row(p95_ms=900.0))) == {"high_latency"}
    assert d.detect(row(p95_ms=450.0)) == []


def test_low_volume_spikes_are_not_alerted(cfg):
    assert RuleDetector(cfg).detect(row(p95_ms=2000.0, error_rate=1.0, request_count=3.0)) == []


def test_missing_telemetry_is_a_quality_alert_not_an_app_failure(cfg):
    gone = {k: None for k in HEALTHY} | {"coverage": 0.0, "freshness_seconds": 90.0}
    found = RuleDetector(cfg).detect(row(**gone))
    assert signals(found) == {"telemetry_missing"}
    assert found[0].family == "quality"


def train(n=200, seed=1):
    r = random.Random(seed)
    return [
        row(
            i,
            p95_ms=r.gauss(140, 12),
            pool_wait_p95_ms=r.gauss(11, 1),
            query_p95_ms=r.gauss(27, 2),
            queue_p95_ms=r.gauss(6, 0.5),
            requests_per_second=r.gauss(2, 0.2),
            dependency_p95_ms=r.gauss(90, 6),
        )
        for i in range(n)
    ]


def test_zero_mad_uses_documented_minimum_scale(cfg):
    d = RobustDetector.fit(train(), cfg)
    assert d.reference["orders"]["error_rate"].mad == 0
    assert d.detect(row(error_rate=0.004)) == []
    assert "high_error_rate" in signals(d.detect(row(error_rate=0.3)))


def test_isolation_forest_is_repeatable_and_calibrated_on_dev(cfg, tmp_path):
    d = IsolationForestDetector.fit(train(), train(60, seed=2), cfg, seed=42, data_digest="abc")
    same = IsolationForestDetector.fit(train(), train(60, seed=2), cfg, seed=42, data_digest="abc")
    # forests need several unusual dimensions; a spike in one of eight can stay below threshold
    bad = row(p95_ms=2200.0, pool_wait_p95_ms=1800.0, queue_p95_ms=900.0, query_p95_ms=700.0,
              dependency_p95_ms=1500.0, requests_per_second=6.0)  # fmt: skip
    assert d.score(bad) == same.score(bad) > d.threshold["orders"]
    assert signals(d.detect(bad)) == {"multivariate_anomaly"}
    assert d.detect(row()) == []
    # incomplete windows are routed to the quality rule instead of being scored
    assert d.detect(row(coverage=0.1)) == []
    path = d.save(tmp_path)
    assert IsolationForestDetector.load(path).score(bad) == d.score(bad)


def test_tampered_model_artifact_is_refused(cfg, tmp_path):
    path = IsolationForestDetector.fit(train(), train(60, seed=2), cfg, 42, "abc").save(tmp_path)
    blob = path / "model.joblib"
    blob.write_bytes(blob.read_bytes() + b"x")
    with pytest.raises(ValueError, match="hash"):
        IsolationForestDetector.load(path)
