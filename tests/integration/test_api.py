import re
import shutil
import time
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from opspilot.api.app import create_app
from opspilot.knowledge.embed import HashEmbedder
from opspilot.runtime import Runtime
from opspilot.settings import Settings
from opspilot.storage import models as m
from opspilot.storage.db import session_scope
from opspilot.timeutil import iso, parse_iso

V1 = "/api/v1"


@pytest.fixture
def make(lab_db, tmp_path):
    opened = []

    def go(scenario="S03", start_worker=False, **kw):
        engine, s, rows = lab_db(scenario)
        settings = Settings(
            _env_file=None, database_url=str(engine.url), checkpoint_db=tmp_path / "cp.db",
            index_dir=tmp_path / "idx", llm_enabled=False, **kw,
        )  # fmt: skip
        rt = Runtime(settings, embedder=HashEmbedder())
        rt.index.build("knowledge")
        rt.replay(s.run_id, rows)
        client = TestClient(
            create_app(settings, rt, start_worker), base_url="http://127.0.0.1:8000"
        )
        client.__enter__()
        opened.append(client)
        return client, rt, s

    yield go
    for c in opened:
        c.__exit__(None, None, None)


def first_incident(c):
    return c.get(f"{V1}/incidents").json()["items"][0]


def begin(c, inc, key="k1", seconds=180, **kw):
    as_of = iso(parse_iso(inc["start"]) + timedelta(seconds=seconds))
    body = {"mode": "playbook", "as_of": as_of, **kw}
    return c.post(
        f"{V1}/incidents/{inc['incident_id']}/investigations",
        json=body,
        headers={"Idempotency-Key": key},
    )


def test_operator_workflow_over_http(make):
    c, rt, _ = make()
    inc = first_incident(c)
    r = begin(c, inc)
    assert r.status_code == 202 and r.json()["status"] == "QUEUED"
    inv, url = r.json()["investigation_id"], r.json()["status_url"]
    again = begin(c, inc)
    assert again.json()["investigation_id"] == inv
    assert begin(c, inc, seconds=150).status_code == 409
    with session_scope(rt.engine) as s:
        assert s.scalar(select(func.count()).select_from(m.Job)) == 1
    rt.worker.run_once()
    st = c.get(url).json()
    assert st["status"] == "AWAITING_REVIEW" and st["stage"] == "report_ready"
    assert st["tool_calls_used"] <= st["tool_calls_limit"] == 12
    ev = c.get(f"{url}/evidence?limit=3").json()
    assert len(ev["items"]) == 3 and ev["total"] > 3
    one = ev["items"][0]["evidence_id"]
    assert c.get(f"{url}/evidence/{one}").json()["digest"]
    [rep] = c.get(f"{url}/reports").json()["items"]
    assert rep["report_id"] == st["draft_report_id"]
    md = c.get(f"{V1}/reports/{rep['report_id']}/export?format=md")
    assert "attachment" in md.headers["content-disposition"] and "Report status:** draft" in md.text
    body = {"revision": 1, "decision": "approve", "note": "ok"}
    rv = c.post(
        f"{V1}/reports/{rep['report_id']}/reviews", json=body, headers={"Idempotency-Key": "r1"}
    )
    dup = c.post(
        f"{V1}/reports/{rep['report_id']}/reviews", json=body, headers={"Idempotency-Key": "r1"}
    )
    assert rv.status_code == 202 and rv.json() == dup.json()
    rt.worker.run_once()
    assert c.get(url).json()["status"] == "COMPLETED"
    assert "approve" in c.get(f"{V1}/reports/{rep['report_id']}/export?format=md").text
    assert c.get(f"{V1}/reports/{rep['report_id']}/export?format=json").json()["payload"][
        "disposition"
    ]
    tools = c.get(f"{url}/tool-calls").json()["items"]
    assert tools and {"tool", "arguments", "status", "elapsed_ms"} <= set(tools[0])


def test_events_are_paged_and_streamed_with_resume(make):
    c, rt, _ = make()
    inv = begin(c, first_incident(c)).json()["investigation_id"]
    rt.worker.run_once()
    url = f"{V1}/investigations/{inv}/events"
    items = c.get(url).json()["items"]
    assert [e["seq"] for e in items] == list(range(1, len(items) + 1))
    assert c.get(f"{url}?after=2").json()["items"][0]["seq"] == 3
    r = c.get(url, headers={"Accept": "text/event-stream", "Last-Event-ID": "2"})
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "id: 3\n" in r.text and "id: 2\n" not in r.text


def test_api_stays_responsive_while_worker_runs(make):
    c, _, _ = make(start_worker=True)
    inv = begin(c, first_incident(c)).json()["investigation_id"]
    slowest, deadline = 0.0, time.monotonic() + 30
    while time.monotonic() < deadline:
        t = time.perf_counter()
        status = c.get(f"{V1}/investigations/{inv}").json()["status"]
        slowest = max(slowest, time.perf_counter() - t)
        if status == "AWAITING_REVIEW":
            break
        time.sleep(0.02)
    assert status == "AWAITING_REVIEW" and slowest < 2


def test_evidence_is_confined_to_its_investigation(make):
    c, rt, _ = make()
    inc = first_incident(c)
    a, b = begin(c, inc, "a").json(), begin(c, inc, "b", seconds=150).json()
    rt.worker.run_once()
    assert c.get(f"{V1}/investigations/{a['investigation_id']}/evidence/E01").status_code == 200
    r = c.get(f"{V1}/investigations/{b['investigation_id']}/evidence/E01")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


def test_incident_lifecycle_and_versions(make):
    c, rt, s = make()
    inc = first_incident(c)
    url = f"{V1}/incidents/{inc['incident_id']}"
    detail = c.get(url).json()
    assert detail["alerts"] and detail["events"] and detail["topology"]
    assert detail["interval"]["cutoff_max"] and detail["default_cutoff"]
    assert detail["status"] == "RESOLVED"  # recovered during the recording
    a, _ = rt.repo.run_bounds(s.run_id)
    body = {"run_id": s.run_id, "services": ["orders"], "start": iso(a + timedelta(minutes=5)),
            "end": iso(a + timedelta(minutes=8)), "title": "Customer report"}  # fmt: skip
    url = f"{V1}/incidents/{c.post(f'{V1}/incidents', json=body).json()['incident_id']}"
    detail = c.get(url).json()
    assert c.post(f"{url}/acknowledge", json={"version": 99}).status_code == 409
    assert c.post(f"{url}/acknowledge", json={"version": detail["version"]}).status_code == 200
    now = c.get(url).json()
    assert now["status"] == "ACKNOWLEDGED"
    assert (
        c.post(
            f"{url}/resolve", json={"version": now["version"], "note": "restarted by owner"}
        ).status_code
        == 200
    )
    assert c.get(f"{V1}/incidents?status=RESOLVED").json()["total"] == 2
    assert c.get(f"{V1}/incidents?service=orders").json()["total"] == 2
    assert c.get(f"{V1}/incidents?service=ghost").json()["total"] == 0
    assert c.get(f"{V1}/incidents?status=OPEN").json()["total"] == 0


def test_manual_incident(make):
    c, rt, s = make("S00")
    a, _ = rt.repo.run_bounds(s.run_id)
    body = {"run_id": s.run_id, "services": ["orders"], "start": iso(a + timedelta(minutes=5)),
            "end": iso(a + timedelta(minutes=8)), "title": "Customer report"}  # fmt: skip
    r = c.post(f"{V1}/incidents", json=body)
    assert r.status_code == 201 and r.json()["origin"] == "manual"
    assert c.post(f"{V1}/incidents", json={**body, "services": ["nope"]}).status_code == 422
    assert c.post(f"{V1}/incidents", json={**body, "tenant": "x"}).status_code == 422


def test_services_and_metrics(make):
    c, rt, s = make()
    svc = c.get(f"{V1}/services").json()
    assert {x["id"] for x in svc["items"]} == {"gateway", "orders", "payments"}
    assert svc["run_id"] == s.run_id and "freshness_seconds" in svc["items"][0]
    a, b = rt.repo.run_bounds(s.run_id)
    q = {"signal": "http_p95_latency", "start": iso(a), "end": iso(b)}
    r = c.get(f"{V1}/services/orders/metrics", params=q).json()
    assert r["unit"] == "ms" and 5 < len(r["points"]) <= 120
    assert c.get(f"{V1}/services/orders/metrics", params={**q, "signal": "up"}).status_code == 422
    assert c.get(f"{V1}/services/ghost/metrics", params=q).status_code == 404
    long = {**q, "end": iso(a + timedelta(days=9))}
    assert c.get(f"{V1}/services/orders/metrics", params=long).status_code == 422


def test_missing_telemetry_is_null_not_zero(make):
    c, rt, s = make("S07")
    a, b = rt.repo.run_bounds(s.run_id)
    q = {"signal": "http_request_rate", "start": iso(a), "end": iso(b)}
    service = first_incident(c)["services"][0]
    pts = c.get(f"{V1}/services/{service}/metrics", params=q).json()["points"]
    assert any(p["value"] is None for p in pts) and any(p["value"] for p in pts)


def test_errors_are_standard_and_do_not_leak(make, monkeypatch):
    c, rt, _ = make(max_queued_investigations=1)
    inc = first_incident(c)
    assert begin(c, inc, "c", seconds=99999).status_code == 422
    assert begin(c, inc, "a").status_code == 202
    assert begin(c, inc, "b").status_code == 429
    assert c.get(f"{V1}/incidents/INC-9999").json() == {
        "error": {"code": "not_found", "message": "not found"}
    }
    no_key = c.post(
        f"{V1}/incidents/{inc['incident_id']}/investigations", json={"mode": "playbook"}
    )
    assert no_key.status_code == 422
    monkeypatch.setattr(type(rt.repo), "run_bounds", lambda *a: 1 / 0)
    safe = TestClient(c.app, base_url="http://127.0.0.1:8000", raise_server_exceptions=False)
    r = safe.get(f"{V1}/services")
    assert r.status_code == 500 and "ZeroDivision" not in r.text and "Traceback" not in r.text


def test_token_protects_everything_except_liveness(make):
    c, _, _ = make(api_token="s3cret-token")
    assert c.get("/health/live").status_code == 200
    assert c.get(f"{V1}/incidents").status_code == 401
    assert c.get("/metrics").status_code == 401
    assert c.get(f"{V1}/incidents", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert (
        c.get(f"{V1}/incidents", headers={"Authorization": "Bearer s3cret-token"}).status_code
        == 200
    )


def test_browser_attacks_on_loopback_are_blocked(make):
    c, _, _ = make()
    assert c.get(f"{V1}/incidents", headers={"Host": "evil.example"}).status_code == 400
    r = c.post(
        f"{V1}/knowledge/index-jobs",
        headers={"Origin": "http://evil.example", "Idempotency-Key": "x"},
    )
    assert r.status_code == 403
    big = c.post(
        f"{V1}/incidents", content=b"x" * 300_000, headers={"Content-Type": "application/json"}
    )
    assert big.status_code == 413
    assert "default-src 'self'" in c.get("/health/live").headers["content-security-policy"]


def test_knowledge_admin(make):
    c, rt, _ = make()
    docs = c.get(f"{V1}/knowledge/documents").json()
    assert docs["index"]["version"] and {"approved", "draft"} & {d["status"] for d in docs["items"]}
    r = c.post(f"{V1}/knowledge/index-jobs", headers={"Idempotency-Key": "i1"})
    assert r.status_code == 202
    assert rt.worker.run_once()
    assert c.get(f"{V1}/knowledge/index-jobs/{r.json()['job_id']}").json()["status"] == "DONE"


def test_health_metrics_and_docs(make):
    c, rt, _ = make()
    ready = c.get("/health/ready")
    assert ready.status_code == 503 and ready.json()["checks"]["worker"] == "stopped"
    assert ready.json()["checks"]["model"] == "disabled"
    text = c.get("/metrics").text
    assert "opspilot_http_seconds_bucket" in text and "INC-" not in text
    spec = c.get("/openapi.json").json()
    assert f"{V1}/incidents/{{incident_id}}/investigations" in spec["paths"]
    assert not [p for p in spec["paths"] if any(w in p for w in ("fault", "execute", "remediate"))]


def test_evaluation_summary_absent_is_explicit(make, tmp_path):
    c, _, _ = make(results_file=tmp_path / "none.json")
    assert c.get(f"{V1}/evaluation").json() == {"available": False, "summary": None}


def test_edit_and_reject_validation(make):
    c, rt, _ = make()
    inv = begin(c, first_incident(c)).json()["investigation_id"]
    rt.worker.run_once()
    rid = c.get(f"{V1}/investigations/{inv}").json()["draft_report_id"]

    def review(key, **body):
        return c.post(
            f"{V1}/reports/{rid}/reviews",
            json={"revision": 1, "note": "", **body},
            headers={"Idempotency-Key": key},
        )

    assert review("a", decision="reject").status_code == 422
    assert review("b", decision="approve", revision=4).status_code == 409
    assert review("c", decision="execute").status_code == 422
    edit = [
        {
            "cause_id": "db_pool_contention",
            "reasoning_summary": "Edited text",
            "supporting_evidence_ids": ["E03"],
        }
    ]
    assert review("d", decision="edit", edits=edit).status_code == 202
    rt.worker.run_once()
    assert len(c.get(f"{V1}/investigations/{inv}/reports").json()["items"]) == 2


def test_live_services_turn_stale_when_the_source_stops(make, catalog):
    from types import SimpleNamespace

    client, rt, s = make("S00")
    assert client.get(f"{V1}/services").json()["items"][0]["health"] == "ok"
    rt.live = SimpleNamespace(
        run_id=s.run_id, stop=lambda: None, state=SimpleNamespace(available=False)
    )
    now = client.get(f"{V1}/services").json()
    assert {i["health"] for i in now["items"]} == {"stale"}
    assert now["items"][0]["headline"][0]["value"] is None


def test_api_docs_page_loads_nothing_that_the_security_policy_blocks(make, tmp_path):
    dist = tmp_path / "dist"
    source = Path("frontend/public/assets/api-docs")
    shutil.copytree(source, dist / "assets" / "api-docs")
    (dist / "index.html").write_text("<title>app</title>")
    c, _, _ = make(frontend_dir=dist)
    page = c.get("/docs")
    assert page.status_code == 200
    assert "script-src" not in page.headers["content-security-policy"]  # default-src 'self' applies
    links = re.findall(r'(?:src|href)="([^"]+)"', page.text)
    assert links and all(x.startswith("/assets/api-docs/") for x in links)
    assert not re.search(r"<script(?![^>]*\bsrc=)", page.text)
    assert "/openapi.json" in c.get("/assets/api-docs/start.js").text
    assert "cdn." not in c.get("/redoc").text


def test_incident_names_failing_and_slow_endpoints(make):
    c, rt, s = make()
    inc = first_incident(c)
    r = c.get(f"{V1}/incidents/{inc['incident_id']}/endpoints").json()
    assert r["slow_ms"] == next(x.absolute for x in rt.detection.rules if x.feature == "p95_ms")
    assert r["measured"] >= len(r["items"]) > 0
    assert "/orders" in {e["route"] for e in r["items"]}
    for e in r["items"]:
        assert e["service"] in inc["services"]
        assert e["errors"] > 0 or e["p95_ms"] > r["slow_ms"]
    assert c.get(f"{V1}/incidents/INC-9999/endpoints").status_code == 404


def test_endpoints_cover_at_most_the_last_hour(make):
    c, rt, s = make()
    iid = first_incident(c)["incident_id"]
    with session_scope(rt.engine) as db:
        row = db.get_one(m.Incident, iid)
        row.start_us = row.last_seen_us - 5 * 3600 * 1_000_000
    r = c.get(f"{V1}/incidents/{iid}/endpoints").json()
    assert parse_iso(r["end"]) - parse_iso(r["start"]) == timedelta(hours=1)
