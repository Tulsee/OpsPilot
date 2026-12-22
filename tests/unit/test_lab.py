import json
import random

import pytest

from lab.runner import load_scenarios, simulate_session
from lab.shared.behavior import Fault, FaultController, LabModel
from opspilot.schemas.telemetry import ChangeEvent, LogRecord, MetricSample, Span

SHORT = {"warmup_s": 120, "fault_s": 120, "cooldown_s": 60}


def session(scenario, seed=7, **kw):
    return simulate_session(scenario, seed=seed, **{**SHORT, **kw})


def test_faults_expire_and_are_bounded():
    c = FaultController([Fault("payment_delay", start=10, end=20, amount=0.5)])
    assert c.active("payment_delay", 9.9) is None
    assert c.active("payment_delay", 15) is not None
    assert c.active("payment_delay", 20) is None
    for bad in (
        {"mode": "payment_delay", "amount": 60},
        {"mode": "payment_error", "amount": 1.5},
        {"mode": "rm_rf", "amount": 1},
    ):
        with pytest.raises(ValueError):
            Fault(bad["mode"], start=0, end=10, amount=bad["amount"])
    with pytest.raises(ValueError, match="duration"):
        Fault("payment_delay", start=0, end=9999, amount=1)


def test_model_is_healthy_without_faults():
    m = LabModel(random.Random(1), FaultController([]))
    waits = [m.order_plan(t * 0.5).pool_wait for t in range(200)]
    assert max(waits) < 0.1


def test_simulated_records_match_canonical_contract_and_correlate():
    s = session("S00")
    logs = [LogRecord.model_validate(r) for r in s.logs]
    spans = [Span.model_validate(r) for r in s.spans]
    metrics = [MetricSample.model_validate(r) for r in s.metrics]
    [ChangeEvent.model_validate(r) for r in s.changes]
    assert all(r.trace_id for r in logs)
    by_trace = {}
    for sp in spans:
        by_trace.setdefault(sp.trace_id, set()).add(sp.service)
    assert {"gateway", "orders", "payments"} in by_trace.values()
    assert {m.metric for m in metrics if m.service == "orders"} >= {
        "http_requests_total",
        "db_pool_wait_seconds",
        "db_query_duration_seconds",
    }


def test_same_seed_is_reproducible():
    a, b = session("S03"), session("S03")
    assert a.logs == b.logs and a.metrics == b.metrics and a.spans == b.spans
    assert a.run_id == b.run_id != session("S03", seed=8).run_id


@pytest.mark.parametrize("sid", sorted(load_scenarios()))
def test_runtime_output_never_reveals_ground_truth(sid):
    s = session(sid)
    text = json.dumps([s.logs, s.metrics, s.spans, s.changes, s.run_id]).lower()
    for word in ("scenario", "fault", "inject", "ground", sid.lower() + '"', "expected_disp"):
        assert word not in text
    for cause in s.truth["causes"]:
        if cause != "normal":
            assert cause not in text
    assert s.truth["injection_verified"] is True


def test_telemetry_gap_stops_one_service_stream():
    s = session("S07")
    f = s.truth["faults"][0]
    during = [m for m in s.metrics if f["start_utc"] < m["event_time"] < f["end_utc"]]
    assert during
    assert not [m for m in during if m["service"] == f["service"]]
    assert [x for x in s.logs if x["service"] == f["service"]]


def test_pool_scenario_produces_symptoms_only_during_interval():
    s = session("S03")
    f = s.truth["faults"][0]
    hits = [x["event_time"] for x in s.logs if x["event_code"] == "POOL_WAIT_TIMEOUT"]
    assert hits
    assert min(hits) >= f["start_utc"]
    # a request admitted just before expiry may still time out up to 2 s later
    late = [t for t in hits if t > f["end_utc"]]
    assert len(late) <= len(hits) * 0.1
