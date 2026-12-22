"""Operator corrections: merge, split, confirmed cause and published postmortems."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select
from test_api import V1, begin, first_incident, make  # noqa: F401  (fixture)

from opspilot.incidents.manager import ConflictError
from opspilot.storage import models as m
from opspilot.storage.db import session_scope
from opspilot.timeutil import parse_iso, utcnow


def post(c, path, key=None, **body):
    return c.post(f"{V1}{path}", json=body, headers={"Idempotency-Key": key} if key else {})


def manual(c, inc, services, title="reported by a customer"):
    body = {"run_id": inc["run_id"], "services": services, "title": title,
            "start": inc["start"], "end": inc["last_seen"]}  # fmt: skip
    return c.post(f"{V1}/incidents", json=body).json()


def approved_report(c, rt, decision="approve", note="", **review):
    inc = first_incident(c)
    inv = begin(c, inc).json()["investigation_id"]
    assert rt.worker.run_once()
    report = c.get(f"{V1}/investigations/{inv}/reports").json()["items"][0]
    r = post(c, f"/reports/{report['report_id']}/reviews", "r1", revision=1, decision=decision, note=note, **review)  # fmt: skip
    assert r.status_code == 202, r.text
    assert rt.worker.run_once()
    return inc, c.get(f"{V1}/investigations/{inv}/reports").json()["items"][-1]


# -- split and merge ---------------------------------------------------------


def test_split_moves_chosen_alerts_and_merge_puts_them_back(make):  # noqa: F811
    c, _, _ = make()
    inc = first_incident(c)
    before = c.get(f"{V1}/incidents/{inc['incident_id']}").json()
    moved = [a["alert_id"] for a in before["alerts"] if a["service"] == "gateway"]
    r = post(c, f"/incidents/{inc['incident_id']}/split", version=inc["version"], alert_ids=moved)
    assert r.status_code == 201, r.text
    new = c.get(f"{V1}/incidents/{r.json()['incident_id']}").json()
    old = c.get(f"{V1}/incidents/{inc['incident_id']}").json()
    assert (new["services"], old["services"]) == (["gateway"], ["orders"])
    assert {a["alert_id"] for a in new["alerts"]} == set(moved)
    assert len(old["alerts"]) + len(moved) == len(before["alerts"])

    r = post(c, f"/incidents/{inc['incident_id']}/merge", version=old["version"],
             other_id=new["incident_id"], other_version=new["version"])  # fmt: skip
    assert r.status_code == 200, r.text
    again = c.get(f"{V1}/incidents/{inc['incident_id']}").json()
    assert len(again["alerts"]) == len(before["alerts"])
    assert again["services"] == before["services"]
    assert again["impact"] == before["impact"]
    gone = c.get(f"{V1}/incidents/{new['incident_id']}").json()
    assert gone["status"] == "MERGED" and gone["alerts"] == []
    assert gone["events"][-1]["detail"]["into"] == inc["incident_id"]
    assert post(c, f"/incidents/{new['incident_id']}/resolve", version=gone["version"], note="x").status_code == 409  # fmt: skip


def test_replaying_after_a_split_keeps_the_operators_grouping(make, prepared):  # noqa: F811
    c, rt, s = make()
    inc = first_incident(c)
    alerts = c.get(f"{V1}/incidents/{inc['incident_id']}").json()["alerts"]
    moved = [a["alert_id"] for a in alerts if a["service"] == "gateway"]
    new = post(c, f"/incidents/{inc['incident_id']}/split", version=inc["version"], alert_ids=moved).json()  # fmt: skip
    rt.replay(s.run_id, prepared("S03")[2])
    assert c.get(f"{V1}/incidents").json()["total"] == 2
    assert {a["alert_id"] for a in c.get(f"{V1}/incidents/{new['incident_id']}").json()["alerts"]} == set(moved)  # fmt: skip


@pytest.mark.parametrize("choose", [lambda a: [], lambda a: a, lambda a: ["al-unknown"]])
def test_split_needs_some_but_not_all_alerts(make, choose):  # noqa: F811
    c, _, _ = make()
    inc = first_incident(c)
    ids = [a["alert_id"] for a in c.get(f"{V1}/incidents/{inc['incident_id']}").json()["alerts"]]
    r = post(c, f"/incidents/{inc['incident_id']}/split", version=inc["version"], alert_ids=choose(ids))  # fmt: skip
    assert r.status_code == 422
    assert c.get(f"{V1}/incidents").json()["total"] == 1


def test_merge_rejects_itself_stale_versions_and_other_recordings(make):  # noqa: F811
    c, rt, _ = make()
    inc = first_incident(c)
    other = manual(c, inc, ["payments"])
    path = f"/incidents/{inc['incident_id']}/merge"
    same = post(c, path, version=inc["version"], other_id=inc["incident_id"], other_version=1)
    assert same.status_code == 422
    stale = post(c, path, version=inc["version"], other_id=other["incident_id"], other_version=9)
    assert stale.status_code == 409
    with session_scope(rt.engine) as s:
        run = s.get_one(m.IngestionRun, inc["run_id"])
        s.add(m.IngestionRun(run_id="run-other", environment=run.environment, source_kind=run.source_kind,
                             manifest_sha256="x", status="complete", cursor={}, counts={}, created_us=1))  # fmt: skip
        s.flush()
        s.get_one(m.Incident, other["incident_id"]).run_id = "run-other"
    r = post(c, path, version=inc["version"], other_id=other["incident_id"], other_version=1)
    assert r.status_code == 422
    assert c.get(f"{V1}/incidents/{other['incident_id']}").json()["status"] == "OPEN"


def test_a_manual_report_can_be_merged_into_a_detected_incident(make):  # noqa: F811
    c, _, _ = make()
    inc = first_incident(c)
    other = manual(c, inc, ["payments"])
    r = post(c, f"/incidents/{inc['incident_id']}/merge", version=inc["version"],
             other_id=other["incident_id"], other_version=1)  # fmt: skip
    assert r.status_code == 200 and "payments" in r.json()["services"]


def test_merge_is_refused_while_the_other_incident_is_being_investigated(make):  # noqa: F811
    c, rt, _ = make()
    inc = first_incident(c)
    other = manual(c, inc, ["orders"])
    begin(c, other)
    with pytest.raises(ConflictError):
        rt.incidents.merge(inc["incident_id"], "x", inc["version"], other["incident_id"], 1)


# -- confirmed cause ---------------------------------------------------------


def test_an_engineer_can_confirm_a_cause_without_changing_the_report(make):  # noqa: F811
    c, rt, _ = make()
    inc, report = approved_report(c, rt)
    now = c.get(f"{V1}/incidents/{inc['incident_id']}").json()
    body = {"version": now["version"], "cause_id": "db_pool_contention", "service": "orders",
            "basis": "Pool size was raised in a test and the wait disappeared. password=hunter2"}  # fmt: skip
    r = post(c, f"/incidents/{inc['incident_id']}/confirm-cause", **body)
    assert r.status_code == 200, r.text
    d = c.get(f"{V1}/incidents/{inc['incident_id']}").json()
    [entry] = d["confirmed_causes"]
    assert entry["cause_id"] == "db_pool_contention" and entry["actor"] == "local-engineer"
    assert "hunter2" not in entry["basis"]
    after = c.get(f"{V1}/investigations/{report['investigation_id']}/reports").json()["items"][-1]
    assert after["payload"] == report["payload"]


@pytest.mark.parametrize("change", [{"cause_id": "gremlins"}, {"basis": "  "}, {"service": "billing"}])  # fmt: skip
def test_confirmation_needs_a_known_cause_service_and_basis(make, change):  # noqa: F811
    c, _, _ = make()
    inc = first_incident(c)
    body = {"version": inc["version"], "cause_id": "db_pool_contention", "service": "orders", "basis": "seen"}  # fmt: skip
    r = post(c, f"/incidents/{inc['incident_id']}/confirm-cause", **(body | change))
    assert r.status_code == 422


# -- postmortems -------------------------------------------------------------


def test_approved_report_becomes_searchable_only_after_publication(make, tmp_path):  # noqa: F811
    c, rt, _ = make(data_root=tmp_path / "data")
    inc, report = approved_report(c, rt)
    draft = c.get(f"{V1}/reports/{report['report_id']}/postmortem").json()
    text = draft["body"]
    assert "not independently confirmed" in text
    for private in (inc["incident_id"], inc["run_id"], report["investigation_id"], "E0"):
        assert private not in text
    started = utcnow()
    body = {"title": "Orders waited for storage connections", "body": text + "\nContact jane.doe@example.com"}  # fmt: skip
    r = post(c, f"/reports/{report['report_id']}/postmortem", "p1", **body)
    assert r.status_code == 202, r.text
    assert post(c, f"/reports/{report['report_id']}/postmortem", "p1", **body).json() == r.json()
    assert rt.worker.run_once()
    [doc] = [d for d in c.get(f"{V1}/knowledge/documents").json()["items"] if d["doc_id"] == r.json()["doc_id"]]  # fmt: skip
    assert (doc["kind"], doc["status"], doc["revision"]) == ("postmortem", "approved", 1)
    stored = next((tmp_path / "data" / "postmortems").glob("*.md")).read_text(encoding="utf-8")
    assert "jane.doe" not in stored

    def found(at):
        hits = rt.index.search("orders waited storage connections postmortem", ["orders"], at, "bm25", 20).hits  # fmt: skip
        return doc["doc_id"] in {h.doc_id for h in hits}

    assert found(utcnow())
    assert not found(started)  # an investigation of an earlier moment cannot see it

    r2 = post(c, f"/reports/{report['report_id']}/postmortem", "p2", **body)
    assert r2.json()["revision"] == 2


def test_drafts_and_rejected_reports_cannot_be_published(make, tmp_path):  # noqa: F811
    c, rt, _ = make(data_root=tmp_path / "data")
    _, report = approved_report(c, rt, "reject", "wrong service")
    body = {"title": "A title", "body": "## Symptoms\nSlow."}
    r = post(c, f"/reports/{report['report_id']}/postmortem", "p1", **body)
    assert r.status_code == 409
    assert not (tmp_path / "data" / "postmortems").exists()


def test_postmortem_text_cannot_replace_its_own_metadata(make, tmp_path):  # noqa: F811
    c, rt, _ = make(data_root=tmp_path / "data")
    _, report = approved_report(c, rt)
    body = {"title": "x\n---\nstatus: approved", "body": "---\nservices: []\n---\n# Other title\nText"}  # fmt: skip
    r = post(c, f"/reports/{report['report_id']}/postmortem", "p1", **body)
    assert r.status_code in (202, 422)
    if r.status_code == 202:
        assert rt.worker.run_once()
        with session_scope(rt.engine) as s:
            doc = s.scalars(select(m.Document).where(m.Document.doc_id == r.json()["doc_id"])).one()
        assert doc.services == ["gateway", "orders"] and "\n" not in doc.title


# -- metrics -----------------------------------------------------------------


def test_own_metrics_cover_the_planned_signals(make):  # noqa: F811
    c, rt, _ = make()
    approved_report(c, rt)
    text = c.get("/metrics").text
    for name in ("opspilot_retrieval_seconds_count", "opspilot_retrieval_candidates_sum",
                 "opspilot_alerts_total", "opspilot_tool_cache_hits_total", "opspilot_budget_exhausted_total",
                 "opspilot_detector_seconds_count", "opspilot_process_resident_memory_bytes",
                 "opspilot_process_cpu_seconds_total", "opspilot_model_tokens_total",
                 "opspilot_source_lag_seconds"):  # fmt: skip
        assert name in text, name


# -- concurrency and request guards ------------------------------------------


def test_incidents_created_at_the_same_moment_all_succeed(make):  # noqa: F811
    c, rt, _ = make()
    inc = first_incident(c)
    a, b = parse_iso(inc["start"]), parse_iso(inc["last_seen"])
    args = ("local-demo", inc["run_id"], ["orders"], a, b, "same moment", "x")
    with ThreadPoolExecutor(8) as pool:
        made = list(pool.map(lambda _: rt.incidents.create_manual(*args), range(16)))
    assert len(set(made)) == 16


def test_writes_from_another_port_of_this_computer_are_refused(make):  # noqa: F811
    c, _, _ = make()
    inc = first_incident(c)
    path = f"{V1}/incidents/{inc['incident_id']}/acknowledge"
    body = {"version": inc["version"]}
    other = c.post(path, json=body, headers={"Origin": "http://127.0.0.1:3000"})
    assert other.status_code == 403
    assert c.post(path, json=body, headers={"Origin": "http://127.0.0.1:8000"}).status_code != 403


def test_a_worker_that_lost_its_lease_cannot_finish_the_job(make):  # noqa: F811
    c, rt, _ = make()
    begin(c, first_incident(c))
    job = rt.queue.claim("first")
    with session_scope(rt.engine) as s:
        s.get_one(m.Job, job.job_id).lease_until_us = 1
    assert rt.queue.claim("second").job_id == job.job_id
    rt.queue.complete(job.job_id, "first")
    with session_scope(rt.engine) as s:
        assert s.get_one(m.Job, job.job_id).status == "RUNNING"
