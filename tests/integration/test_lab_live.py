import httpx

from lab.runner import live_session
from lab.shared.behavior import FaultController
from lab.shared.serve import LabCluster
from opspilot.schemas.telemetry import LogRecord, MetricSample, Span


async def test_one_request_propagates_trace_across_real_services():
    async with LabCluster(seed=1, controller=FaultController([])) as lab:
        async with httpx.AsyncClient(timeout=5) as c:
            for port in lab.ports.values():
                assert (await c.get(f"http://127.0.0.1:{port}/health")).json()["status"] == "ok"
            r = await c.post(
                f"http://127.0.0.1:{lab.ports['gateway']}/orders",
                json={"item": "demo-1", "quantity": 1},
            )
            assert r.status_code == 200
            text = (await c.get(f"http://127.0.0.1:{lab.ports['orders']}/metrics")).text
            assert 'http_requests_total{route="/orders",service="orders",status="200"} 1.0' in text
    traces = {s["trace_id"] for s in lab.recorder.spans}
    assert len(traces) == 1
    assert {s["service"] for s in lab.recorder.spans} == {"gateway", "orders", "payments"}
    ops = {s["operation"] for s in lab.recorder.spans}
    assert {"db.pool.wait", "db.query", "call payments", "POST /authorize"} <= ops
    ids = {s["span_id"] for s in lab.recorder.spans}
    roots = [s for s in lab.recorder.spans if s["parent_span_id"] not in ids]
    assert len(roots) == 1 and roots[0]["service"] == "gateway"


async def test_short_live_session_is_canonical():
    s = await live_session("S02", seed=3, warmup_s=2, fault_s=2, cooldown_s=1, scrape_s=1, rate=8)
    [LogRecord.model_validate(x) for x in s.logs]
    [Span.model_validate(x) for x in s.spans]
    assert [MetricSample.model_validate(x) for x in s.metrics]
    assert s.truth["injection_verified"]
