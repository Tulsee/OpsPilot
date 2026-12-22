import json
import time
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from opspilot.agent.llm import ModelError
from opspilot.jobs.queue import IdempotencyConflict, JobQueue, QueueFull
from opspilot.knowledge.embed import HashEmbedder
from opspilot.reports.review import ReviewConflict, ReviewInvalid, submit_review
from opspilot.runtime import Runtime
from opspilot.settings import Settings
from opspilot.storage import models as m
from opspilot.storage.db import session_scope
from opspilot.timeutil import from_us
from opspilot.verification.verifier import Verifier


class ScriptedModel:
    """Fake provider: answers by inspecting which schema was requested."""

    name = "scripted"

    def __init__(self, plans=None, hypotheses=None):
        self.plans, self.hypotheses, self.calls = plans or [], hypotheses, 0
        self.last_usage = {}

    def generate(self, messages, schema, limits):
        self.calls += 1
        if "calls" in schema["properties"]:
            return json.dumps(self.plans.pop(0) if self.plans else {"calls": [], "stop": True})
        if isinstance(self.hypotheses, Exception):
            raise self.hypotheses
        return json.dumps(self.hypotheses or {"hypotheses": []})


POOL = {
    "hypotheses": [
        {
            "cause_id": "db_pool_contention",
            "affected_component": "orders",
            "supporting_evidence_ids": ["E06"],
        }
    ]
}


@pytest.fixture
def make(lab_db, catalog, tmp_path):
    runtimes = []

    def go(scenario="S03", provider=None, **kw):
        engine, s, rows = lab_db(scenario)
        settings = Settings(
            _env_file=None, database_url=str(engine.url), checkpoint_db=tmp_path / "cp.db",
            index_dir=tmp_path / "idx", llm_enabled=provider is not None, **kw,
        )  # fmt: skip

        def boot():
            rt = Runtime(settings, embedder=HashEmbedder(), provider=provider)
            runtimes.append(rt)
            return rt

        rt = boot()
        rt.index.build("knowledge")
        rt.replay(s.run_id, rows)
        with session_scope(engine) as db:
            inc = db.scalars(select(m.Incident)).first()
        return rt, inc, boot

    yield go
    for r in runtimes:
        r.close()


def start(rt, inc, mode="playbook", key="k1", seconds=180):
    as_of = from_us(inc.start_us) + timedelta(seconds=seconds)
    return rt.queue.request_investigation(
        inc.incident_id, as_of, mode, "alice", key
    ).investigation_id


def row(rt, model, key):
    with session_scope(rt.engine) as s:
        return s.get(model, key)


def report_of(rt, inv, revision=1):
    with session_scope(rt.engine) as s:
        return s.scalar(
            select(m.Report).where(m.Report.investigation_id == inv, m.Report.revision == revision)
        )


def total(rt, model):
    with session_scope(rt.engine) as s:
        return s.scalar(select(func.count()).select_from(model))


def test_graph_reaches_review_then_approval_completes(make):
    rt, inc, _ = make()
    inv = start(rt, inc)
    assert rt.worker.run_once() is True
    i = row(rt, m.Investigation, inv)
    assert (i.status, i.disposition) == ("AWAITING_REVIEW", "supported_hypothesis")
    rep = report_of(rt, inv)
    assert rep.status == "draft"
    submit_review(rt.engine, rt.queue, rep.report_id, 1, "bob", "approve", "looks right", "rv1")
    rt.worker.run_once()
    assert row(rt, m.Investigation, inv).status == "COMPLETED"
    assert report_of(rt, inv).status == "approved"
    # the outage itself is a separate lifecycle and is untouched by approval
    assert row(rt, m.Incident, inc.incident_id).status == inc.status
    assert rt.worker.run_once() is False


def test_draft_review_survives_restart_without_duplicates(make):
    rt, inc, boot = make()
    inv = start(rt, inc)
    rt.worker.run_once()
    before = (total(rt, m.Evidence), total(rt, m.ToolCall))
    rt.close()
    again = boot()
    rep = report_of(again, inv)
    submit_review(again.engine, again.queue, rep.report_id, 1, "bob", "approve", "", "rv1")
    again.worker.run_once()
    assert row(again, m.Investigation, inv).status == "COMPLETED"
    assert before == (total(again, m.Evidence), total(again, m.ToolCall))
    assert total(again, m.Report) == 1


def test_crash_midway_recovers_from_lease_and_checkpoint(make, monkeypatch):
    rt, inc, boot = make()
    inv = start(rt, inc)
    job = rt.queue.claim("dead-worker")
    real = Verifier.verify

    def die(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(Verifier, "verify", die)
    with pytest.raises(KeyboardInterrupt):
        rt.worker.process(job)
    monkeypatch.setattr(Verifier, "verify", real)
    calls = total(rt, m.ToolCall)
    assert calls > 0
    rt.close()
    again = boot()
    assert again.worker.run_once() is False  # lease still held by the dead worker
    with session_scope(again.engine) as s:
        s.execute(update(m.Job).values(lease_until_us=1))
    assert again.worker.run_once() is True
    assert row(again, m.Investigation, inv).status == "AWAITING_REVIEW"
    assert total(again, m.Report) == 1
    with session_scope(again.engine) as s:
        hashes = s.scalars(select(m.ToolCall.request_hash)).all()
        digests = s.scalars(select(m.Evidence.digest)).all()
    assert len(hashes) == len(set(hashes)) and len(digests) == len(set(digests))


def test_failing_job_is_retried_then_marked_failed(make, monkeypatch):
    rt, inc, _ = make()
    inv = start(rt, inc)
    monkeypatch.setattr(type(rt.steps), "_call", lambda *a: 1 / 0)
    for _ in range(3):
        assert rt.worker.run_once()
    assert rt.worker.run_once() is False
    i = row(rt, m.Investigation, inv)
    assert i.status == "FAILED" and i.error == "ZeroDivisionError"


def test_idempotent_requests_conflicts_and_queue_limit(make):
    rt, inc, _ = make(max_queued_investigations=2)
    a = start(rt, inc, key="same")
    assert start(rt, inc, key="same") == a
    with pytest.raises(IdempotencyConflict):
        start(rt, inc, key="same", seconds=150)
    start(rt, inc, key="other")
    with pytest.raises(QueueFull):
        start(rt, inc, key="third")
    assert total(rt, m.Job) == 2


def test_cancellation_is_honoured(make):
    rt, inc, _ = make()
    inv = start(rt, inc)
    rt.queue.cancel(inv, "alice")
    rt.worker.run_once()
    assert row(rt, m.Investigation, inv).status == "CANCELLED"
    assert total(rt, m.Report) == 0


def test_review_rules(make):
    rt, inc, _ = make()
    inv = start(rt, inc)
    rt.worker.run_once()
    rid = report_of(rt, inv).report_id

    def review(*a, **k):
        return submit_review(rt.engine, rt.queue, rid, *a, **k)

    with pytest.raises(ReviewConflict):
        review(7, "bob", "approve", "", "x")
    with pytest.raises(ReviewInvalid):
        review(1, "bob", "launch", "", "x")
    with pytest.raises(ReviewInvalid, match="reason"):
        review(1, "bob", "reject", " ", "x")
    first = review(1, "bob", "reject", "wrong service", "rv")
    assert review(1, "bob", "reject", "wrong service", "rv") == first
    with pytest.raises(IdempotencyConflict):
        review(1, "bob", "approve", "", "rv")
    with pytest.raises(ReviewConflict):
        review(1, "eve", "approve", "", "rv2")
    rt.worker.run_once()
    assert report_of(rt, inv).status == "rejected"
    assert total(rt, m.Review) == 1


def test_edit_creates_new_revision_and_keeps_the_original(make):
    rt, inc, _ = make()
    inv = start(rt, inc)
    rt.worker.run_once()
    rep = report_of(rt, inv)
    bad = [
        {
            "cause_id": "db_pool_contention",
            "reasoning_summary": "x",
            "supporting_evidence_ids": ["E99"],
        }
    ]
    with pytest.raises(ReviewInvalid, match="E99"):
        submit_review(rt.engine, rt.queue, rep.report_id, 1, "bob", "edit", "", "e0", edits=bad)
    good = [
        {
            "cause_id": "db_pool_contention",
            "reasoning_summary": "Pool size was too small.",
            "supporting_evidence_ids": ["E03"],
        }
    ]
    submit_review(
        rt.engine, rt.queue, rep.report_id, 1, "bob", "edit", "clarified", "e1", edits=good
    )
    rt.worker.run_once()
    v1, v2 = report_of(rt, inv), report_of(rt, inv, 2)
    assert v1.payload == rep.payload and v1.status == "superseded"
    assert v2.status == "approved" and v2.origin == "human_edit"
    h = v2.payload["hypotheses"][0]
    assert h["human_edited"] and h["reasoning_summary"] == "Pool size was too small."


def test_request_more_evidence_opens_child_with_fresh_budget(make):
    rt, inc, _ = make()
    inv = start(rt, inc, seconds=150)
    rt.worker.run_once()
    later = from_us(inc.start_us) + timedelta(seconds=210)
    submit_review(
        rt.engine,
        rt.queue,
        report_of(rt, inv).report_id,
        1,
        "bob",
        "request_more_evidence",
        "check payments",
        "m1",
        as_of=later,
    )
    rt.worker.run_once()  # resume parent
    rt.worker.run_once()  # run child
    with session_scope(rt.engine) as s:
        child = s.scalar(select(m.Investigation).where(m.Investigation.parent_id == inv))
    assert child.status == "AWAITING_REVIEW" and from_us(child.as_of_us) == later
    assert (
        report_of(rt, inv).payload["interval"]["as_of"]
        != report_of(rt, child.investigation_id).payload["interval"]["as_of"]
    )


def test_agent_follow_ups_come_from_the_model_and_are_deduplicated(make):
    trace = {
        "calls": [{"tool": "get_trace_summary", "service": "orders", "purpose": "stage"}],
        "stop": False,
    }
    fake = ScriptedModel([trace, trace], POOL)
    rt, inc, _ = make(provider=fake)
    inv = start(rt, inc, "agentic")
    rt.worker.run_once()
    with session_scope(rt.engine) as s:
        tools = s.scalars(select(m.ToolCall.tool).order_by(m.ToolCall.seq)).all()
    assert tools.count("get_trace_summary") == 1 and "get_recent_changes" not in tools
    i = row(rt, m.Investigation, inv)
    assert i.llm_calls_used == fake.calls <= 5
    assert i.disposition == "supported_hypothesis"


def test_runaway_model_is_stopped_by_hard_limits(make):
    many = [
        {"calls": [{"tool": "get_metric_series", "service": s, "metric": x, "purpose": "p"}
                   for x in ("http_p95_latency", "http_error_rate", "http_request_rate")], "stop": False}
        for s in ("orders", "gateway", "payments") * 5
    ]  # fmt: skip
    rt, inc, _ = make(provider=ScriptedModel(many, POOL), max_tool_calls=8)
    inv = start(rt, inc, "agentic")
    rt.worker.run_once()
    assert total(rt, m.ToolCall) <= 8
    assert row(rt, m.Investigation, inv).llm_calls_used <= 5
    assert report_of(rt, inv) is not None


def test_malicious_plan_cannot_reach_unknown_tools_or_services(make):
    evil = {
        "calls": [{"tool": "restart_service", "service": "orders", "purpose": "x"}],
        "stop": False,
    }
    rt, inc, _ = make(provider=ScriptedModel([evil, evil, evil], POOL))
    inv = start(rt, inc, "agentic")
    rt.worker.run_once()
    with session_scope(rt.engine) as s:
        assert set(s.scalars(select(m.ToolCall.status))) == {"ok"}
    assert row(rt, m.Investigation, inv).status == "AWAITING_REVIEW"


def test_offline_model_falls_back_and_is_marked_degraded(make):
    class Dead(ScriptedModel):
        def generate(self, *a):
            raise ModelError("model_unavailable")

    rt, inc, _ = make(provider=Dead())
    inv = start(rt, inc, "agentic")
    rt.worker.run_once()
    rep = report_of(rt, inv)
    assert rep.disposition == "supported_hypothesis"
    assert rep.payload["run"]["hypotheses_from"] == "playbook"
    assert any("model_unavailable" in w for w in rep.payload["warnings"])


def test_exhausted_deadline_still_produces_partial_report(make):
    rt, inc, _ = make(investigation_timeout_seconds=0.001)
    inv = start(rt, inc)
    rt.worker.run_once()
    rep = report_of(rt, inv)
    assert rep.disposition != "supported_hypothesis"
    assert any("deadline" in w.lower() for w in rep.payload["warnings"])


def test_lease_heartbeat_extends_lease(make):
    rt, inc, _ = make()
    start(rt, inc)
    q = JobQueue(rt.engine, rt.agent_config, lease_seconds=5)
    job = q.claim("w1")
    before = row(rt, m.Job, job.job_id).lease_until_us
    assert q.renew(job.job_id, "w1") and row(rt, m.Job, job.job_id).lease_until_us > before
    assert q.renew(job.job_id, "impostor") is False


def test_model_is_asked_for_hypotheses_once_after_collection(make):
    trace = {"calls": [{"tool": "get_trace_summary", "service": "orders"}], "stop": False}
    logs = {"calls": [{"tool": "get_log_summary", "service": "payments"}], "stop": False}
    fake = ScriptedModel([trace, logs], POOL)
    rt, inc, _ = make(provider=fake)
    start(rt, inc, "agentic")
    rt.worker.run_once()
    assert fake.calls == 3  # two plans, one hypothesis step


def test_window_end_uses_only_what_was_known_at_the_cutoff(make):
    rt, inc, _ = make()
    early = start(rt, inc, key="a", seconds=(inc.last_seen_us - inc.start_us) // 1_000_000 + 30)
    late = start(rt, inc, key="b", seconds=(inc.last_seen_us - inc.start_us) // 1_000_000 + 100)
    rt.worker.run_once()
    rt.worker.run_once()
    a, b = row(rt, m.Investigation, early), row(rt, m.Investigation, late)
    # 30 s after the last abnormal window nobody can know that it was the last one
    assert a.scope["window_end"] == a.scope["as_of"]
    assert b.scope["window_end"] < b.scope["as_of"]


def test_standard_checks_run_when_the_planner_leaves_the_cause_open(make):
    lazy = ScriptedModel([{"calls": [], "stop": True}], {"hypotheses": []})
    rt, inc, _ = make("S05", provider=lazy)
    inv = start(rt, inc, "agentic")
    rt.worker.run_once()
    with session_scope(rt.engine) as s:
        calls = s.scalars(select(m.ToolCall).order_by(m.ToolCall.seq)).all()
    assert "get_recent_changes" in [c.tool for c in calls]
    assert len(calls) <= 12 and lazy.calls == 2
    assert row(rt, m.Investigation, inv).disposition == "supported_hypothesis"


def test_search_model_is_loaded_before_the_first_job(make):
    rt, inc, _ = make()
    order = []
    run_once = rt.worker.run_once
    rt.index.embedder.load = lambda: order.append("load")
    rt.worker.run_once = lambda: order.append("job") or run_once()
    rt.worker.start()
    deadline = time.monotonic() + 10
    while "job" not in order and time.monotonic() < deadline:
        time.sleep(0.02)
    rt.worker.stop()
    assert order[0] == "load"
