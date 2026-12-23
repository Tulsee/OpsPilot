from datetime import timedelta

import pytest
from sqlalchemy import func, select

from opspilot.detection.config import load_detection_config
from opspilot.detection.replay import replay_run
from opspilot.detection.rules import RuleDetector
from opspilot.investigation import create_investigation
from opspilot.storage import models as m
from opspilot.storage.db import session_scope
from opspilot.telemetry.repository import Signal, TelemetryRepository
from opspilot.timeutil import from_us, iso
from opspilot.tools.config import load_agent_config
from opspilot.tools.ledger import EvidenceLedger
from opspilot.tools.registry import TOOLS, BudgetExceeded, ToolRegistry
from opspilot.tools.scope import build_scope

CFG = load_detection_config("configs/detection.yaml")
AGENT = load_agent_config("configs/agent.yaml")


@pytest.fixture
def world(lab_db, catalog):
    def go(scenario="S03", budget=12, as_of_s=120):
        engine, s, rows = lab_db(scenario)
        replay_run(engine, catalog, s.run_id, [RuleDetector(CFG)], CFG, rows)
        with session_scope(engine) as db:
            inc = db.scalars(select(m.Incident)).first()
        as_of = from_us(inc.start_us) + timedelta(seconds=60 + as_of_s)
        inv = create_investigation(
            engine, catalog, inc.incident_id, as_of, "playbook", AGENT, "test"
        )
        scope = build_scope(engine, catalog, inv, AGENT)
        reg = ToolRegistry(engine, TelemetryRepository(engine), catalog, None, AGENT, budget)
        return engine, scope, reg, EvidenceLedger(engine, inv)

    return go


def facts(ledger, result):
    return [ledger.get(i) for i in result.evidence_ids]


def test_metric_summary_is_typed_and_traceable(world):
    _, scope, reg, ledger = world()
    r = reg.execute(
        scope, "get_metric_summary", {"service": "orders", "metric": "db_pool_wait_p95"}, "check"
    )
    [e] = facts(ledger, r)
    assert e.evidence_id == "E01" and e.kind == "metric_comparison" and e.status == "ok"
    assert e.facts["state"] == "abnormal" and e.facts["value"] > 1000 > e.facts["baseline"]
    assert e.facts["unit"] == "ms" and e.facts["sample_count"] > 20 and len(e.digest) == 64
    assert e.window_end <= scope.as_of


@pytest.mark.parametrize(
    ("tool", "args", "reason"),
    [
        ("get_metric_summary", {"service": "billing", "metric": "db_pool_wait_p95"}, "service_out_of_scope"),
        ("get_metric_summary", {"service": "orders", "metric": "secrets"}, "invalid_arguments"),
        ("get_metric_summary", {"service": "orders", "metric": "db_pool_wait_p95", "sql": "x"}, "invalid_arguments"),
        ("run_shell", {"cmd": "ls"}, "unknown_tool"),
        ("restart_service", {"service": "orders"}, "unknown_tool"),
        ("get_log_summary", {"service": "orders", "start": "2026-12-01T10:00:00", "end": "2026-12-01T10:01:00"}, "invalid_arguments"),
        ("retrieve_runbooks", {"query": "x" * 5000}, "invalid_arguments"),
    ],
)  # fmt: skip
def test_out_of_scope_requests_fail_closed(world, tool, args, reason):
    engine, scope, reg, _ = world()
    r = reg.execute(scope, tool, args, "p")
    assert (r.status, r.error, r.evidence_ids) == ("rejected", reason, [])
    with engine.connect() as c:
        assert c.scalar(select(func.count()).select_from(m.Evidence)) == 0
        assert c.scalar(select(m.ToolCall.status)) == "rejected"


def test_future_and_excessive_intervals_are_rejected(world):
    _, scope, reg, _ = world()
    base = {"service": "orders", "metric": "http_p95_latency"}
    future = {"start": iso(scope.as_of), "end": iso(scope.as_of + timedelta(minutes=5))}
    long = {"start": iso(scope.as_of - timedelta(hours=5)), "end": iso(scope.as_of)}
    backwards = {"start": iso(scope.as_of), "end": iso(scope.as_of - timedelta(minutes=1))}
    assert (
        reg.execute(scope, "get_metric_summary", base | future, "").error == "interval_after_cutoff"
    )
    assert reg.execute(scope, "get_metric_summary", base | long, "").error == "interval_too_long"
    assert (
        reg.execute(scope, "get_metric_summary", base | backwards, "").error == "invalid_interval"
    )


def test_no_data_is_distinct_from_zero(world):
    _, scope, reg, ledger = world("S07")
    r = reg.execute(
        scope, "get_metric_summary", {"service": "orders", "metric": "http_error_rate"}, ""
    )
    [e] = facts(ledger, r)
    assert (e.status, e.facts["value"], e.facts["state"]) == ("no_data", None, "no_data")
    r = reg.execute(
        scope, "get_metric_summary", {"service": "payments", "metric": "http_error_rate"}, ""
    )
    [z] = facts(ledger, r)
    assert z.status == "ok" and z.facts["value"] is not None
    [q] = facts(ledger, reg.execute(scope, "get_data_quality", {"service": "orders"}, ""))
    assert "http_requests_total" in q.facts["stopped_streams"]


def test_duplicate_calls_are_cached_and_do_not_spend_budget(world):
    engine, scope, reg, _ = world(budget=5)
    a = reg.execute(scope, "get_log_summary", {"service": "orders"}, "one")
    b = reg.execute(scope, "get_log_summary", {"service": "orders", "severity": None}, "two")
    assert b.cached and a.evidence_ids == b.evidence_ids
    assert reg.calls_used(scope) == 1


def test_budget_is_durable_and_counts_failures(world):
    engine, scope, reg, _ = world(budget=5)
    for i in range(5):
        reg.execute(scope, "nope", {"i": i}, "")
    fresh = ToolRegistry(engine, TelemetryRepository(engine), reg.catalog, None, AGENT, 5)
    with pytest.raises(BudgetExceeded):
        fresh.execute(scope, "get_log_summary", {"service": "orders"}, "")


def test_adapter_failure_is_recorded_not_invented(world, monkeypatch):
    _, scope, reg, _ = world()

    def boom(*a, **k):
        raise RuntimeError("connect to 10.0.0.1 password=abc failed")

    monkeypatch.setattr(reg.repo, "summary", boom)
    r = reg.execute(
        scope, "get_metric_summary", {"service": "orders", "metric": "http_p95_latency"}, ""
    )
    assert (r.status, r.error, r.evidence_ids) == ("error", "RuntimeError", [])


def test_slow_tool_times_out(world, monkeypatch):
    import time

    engine, scope, reg, _ = world()
    reg.cfg = reg.cfg.model_copy(update={"tool_timeout_seconds": 0.05})
    monkeypatch.setattr(reg.repo, "log_templates", lambda *a, **k: time.sleep(0.4))
    assert reg.execute(scope, "get_log_summary", {"service": "orders"}, "").status == "timeout"


def test_log_trace_change_and_topology_tools(world):
    _, scope, reg, ledger = world("S05")
    [logs] = facts(ledger, reg.execute(scope, "get_log_summary", {"service": "orders"}, ""))
    top = logs.facts["templates"][0]
    assert top["template"] == "ORDER_VALIDATION_ERROR" and top["novel"]
    [tr] = facts(
        ledger, reg.execute(scope, "get_trace_summary", {"service": "orders", "limit": 3}, "")
    )
    assert "slowest" in tr.facts["selection"] and tr.facts["traces"][0]["spans"]
    [ch] = facts(ledger, reg.execute(scope, "get_recent_changes", {"service": "orders"}, ""))
    assert ch.facts["changes"][0]["version"] == "1.4.0"
    [dep] = facts(ledger, reg.execute(scope, "get_dependencies", {"service": "orders"}, ""))
    assert dep.facts["dependencies"] == ["payments"]
    r = reg.execute(
        scope,
        "compare_signals",
        {"service": "orders", "metrics": ["http_p95_latency", "db_pool_wait_p95"]},
        "",
    )
    assert len(r.evidence_ids) == 2


def test_trace_attribution_finds_dominant_stage(world):
    _, scope, reg, ledger = world("S03")
    [tr] = facts(ledger, reg.execute(scope, "get_trace_summary", {"service": "orders"}, ""))
    assert tr.facts["dominant_operation"] == "db.pool.wait"


def test_scope_excludes_services_that_alerted_only_after_the_cutoff(world):
    _, early, _, _ = world("S01", as_of_s=75)
    _, late, _, _ = world("S01", as_of_s=235)
    assert set(early.affected) <= set(late.affected)
    assert early.window_end <= early.as_of < late.as_of


def test_every_planned_tool_exists_and_none_can_write():
    assert set(TOOLS) == {
        "get_incident_summary", "get_metric_summary", "get_metric_series", "get_log_summary",
        "get_trace_summary", "get_dependencies", "get_recent_changes", "retrieve_runbooks",
        "compare_signals", "get_data_quality",
    }  # fmt: skip
    assert Signal.LATENCY_P50 not in AGENT.signals


def test_errors_of_an_outside_service_are_compared_without_a_catalogued_dependency(world, catalog):
    _, scope, reg, ledger = world("S02")  # payments fails, orders calls it
    alone = [x.model_copy(update={"dependencies": []}) for x in catalog.services]
    reg.catalog = catalog.model_copy(update={"services": alone})
    metrics = ["http_error_rate", "dependency_error_rate"]
    r = reg.execute(scope, "compare_signals", {"service": "orders", "metrics": metrics}, "check")
    states = {e.facts["metric"]: e.facts["state"] for e in facts(ledger, r)}
    assert states == {"http_error_rate": "abnormal", "dependency_error_rate": "abnormal"}
    r = reg.execute(scope, "compare_signals", {"service": "payments", "metrics": metrics}, "check")
    assert [e.facts["metric"] for e in facts(ledger, r)] == ["http_error_rate"]
