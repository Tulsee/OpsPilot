from datetime import timedelta

import pytest

from opspilot.schemas.evidence import EvidenceRecord
from opspilot.schemas.reports import Hypothesis
from opspilot.timeutil import parse_iso
from opspilot.tools.scope import InvestigationScope
from opspilot.verification.policy import load_policy
from opspilot.verification.verifier import Verifier

T = parse_iso("2026-12-01T10:05:00Z")
END = T + timedelta(minutes=4)
AS_OF = END + timedelta(seconds=30)
POLICY = load_policy("configs/evidence_policy.yaml")
V = Verifier(POLICY)
SCOPE = InvestigationScope(
    investigation_id="inv-1", incident_id="INC-0001", run_id="r", environment="local-demo",
    source_kind="synthetic_lab", affected=["gateway", "orders"], primary="orders",
    services=["gateway", "orders", "payments"], window_start=T, window_end=END,
    baseline_start=T - timedelta(minutes=5), baseline_end=T, as_of=AS_OF, topology_version="1",
    index_version=None,
)  # fmt: skip


def ev(i, kind, facts, service="orders", source="metrics", status="ok", **kw):
    return EvidenceRecord(
        **{
            "investigation_id": "inv-1", "evidence_id": i, "kind": kind, "source": source,
            "source_kind": "synthetic_lab", "service": service, "window_start": T,
            "window_end": END, "as_of": AS_OF, "status": status, "facts": facts,
            "query_id": "q", "digest": "d" * 64, "tool": "t", **kw,
        }
    )  # fmt: skip


def metric(i, name, state, value=1850.0, baseline=12.0, service="orders", **kw):
    if state == "no_data":
        value = None
    facts = {"metric": name, "unit": "ms", "value": value, "baseline": baseline, "state": state,
             "coverage": 1.0, "sample_count": 120}  # fmt: skip
    return ev(
        i, "metric_comparison", facts, service, status="no_data" if value is None else "ok", **kw
    )


def logs(i, code, n=30, base=0, service="orders"):
    t = {
        "template": code,
        "severity": "ERROR",
        "count": n,
        "baseline_count": base,
        "novel": base == 0,
    }
    return ev(
        i,
        "log_templates",
        {"templates": [t], "window_seconds": 240, "baseline_seconds": 300},
        service,
        "logs",
    )


def doc(i="D01", **kw):
    f = {"doc_id": "runbook-db-pool", "revision": 3, "section": "S", "excerpt": "pool", "title": "Pool",
         "valid_until": None, "valid_from": "2026-10-01T00:00:00Z"}  # fmt: skip
    return ev(i, "document", {**f, **kw}, None, "knowledge", window_start=None, window_end=None)


LATENCY = metric("E01", "http_p95_latency", "abnormal", 2300.0, 180.0)
POOL = metric("E02", "db_pool_wait_p95", "abnormal")
TIMEOUTS = logs("E03", "POOL_WAIT_TIMEOUT")
QUERY_OK = metric("E04", "db_query_p95", "normal", 28.0, 27.0)


def hyp(cause="db_pool_contention", support=("E01", "E02"), **kw):
    return Hypothesis(
        cause_id=cause, affected_component="orders", supporting_evidence_ids=list(support), **kw
    )


def test_supported_hypothesis_keeps_only_real_support():
    r = V.verify(SCOPE, [hyp()], [LATENCY, POOL, TIMEOUTS, QUERY_OK])
    assert r.disposition == "supported_hypothesis"
    f = r.findings[0]
    assert f.cause_id == "db_pool_contention" and f.verdict == "supported"
    assert {"E01", "E02"} <= set(f.supporting_evidence_ids)
    assert f.strength in ("moderate", "strong")


def test_unknown_citation_is_removed_and_reported():
    r = V.verify(SCOPE, [hyp(support=("E02", "E99"))], [LATENCY, POOL, TIMEOUTS, QUERY_OK])
    assert "E99" not in r.findings[0].supporting_evidence_ids
    assert "unknown_citation:E99" in r.findings[0].issues
    assert r.citations_checked == 2 and r.citations_valid == 1


def test_runbook_alone_cannot_support_a_cause():
    r = V.verify(SCOPE, [hyp(support=("D01",), guidance_ids=["D01"])], [doc()])
    assert r.disposition not in ("supported_hypothesis", "multiple_plausible_causes")
    assert all(f.verdict != "supported" for f in r.findings)


def test_wrong_numbers_are_replaced_with_ledger_facts():
    bad = hyp(reasoning_summary="Pool wait reached 9999 ms while latency was 2300 ms.")
    f = V.verify(SCOPE, [bad], [LATENCY, POOL, TIMEOUTS, QUERY_OK]).findings[0]
    assert "9999" not in f.reasoning_summary and "1850" in f.reasoning_summary
    assert "unverified_number:9999" in f.issues
    good = hyp(reasoning_summary="Pool wait rose to 1850 ms.")
    kept = V.verify(SCOPE, [good], [LATENCY, POOL, TIMEOUTS, QUERY_OK]).findings[0]
    assert kept.reasoning_summary == "Pool wait rose to 1850 ms."


def test_out_of_scope_and_future_evidence_is_refused():
    future = POOL.model_copy(update={"window_end": AS_OF + timedelta(seconds=1)})
    other = POOL.model_copy(update={"service": "billing"})
    for bad in (future, other):
        r = V.verify(SCOPE, [hyp(support=("E02",))], [LATENCY, bad])
        assert "out_of_scope_citation:E02" in r.findings[0].issues
        assert r.disposition != "supported_hypothesis"


def test_expired_guidance_is_dropped():
    old = doc(valid_until="2026-11-01T00:00:00Z")
    f = V.verify(
        SCOPE, [hyp(guidance_ids=["D01"])], [LATENCY, POOL, TIMEOUTS, QUERY_OK, old]
    ).findings[0]
    assert f.guidance_ids == [] and "stale_guidance:D01" in f.issues


def test_missing_critical_signals_mean_insufficient_evidence():
    gone = [
        metric(f"E1{i}", n, "no_data")
        for i, n in enumerate(("db_pool_wait_p95", "db_query_p95", "queue_delay_p95"))
    ]
    r = V.verify(SCOPE, [hyp(support=("E01",))], [LATENCY, *gone])
    assert r.disposition == "insufficient_evidence"
    assert any("db_query_p95" in x for x in r.missing_information)


def test_pool_wait_without_query_timing_stays_unresolved_unless_direct_evidence():
    no_query = metric("E04", "db_query_p95", "no_data")
    weak = V.verify(SCOPE, [hyp()], [LATENCY, POOL, no_query])
    assert weak.disposition in ("multiple_plausible_causes", "insufficient_evidence")
    direct = V.verify(SCOPE, [hyp()], [LATENCY, POOL, no_query, TIMEOUTS])
    assert direct.disposition == "supported_hypothesis"
    assert any("db_query_p95" in x for x in direct.findings[0].missing_information)


def test_slow_query_explains_secondary_pool_wait():
    q = metric("E04", "db_query_p95", "abnormal", 1500.0, 27.0)
    r = V.verify(SCOPE, [hyp(), hyp("db_query_latency", ("E04",))], [LATENCY, POOL, q])
    assert r.disposition == "supported_hypothesis"
    assert r.findings[0].cause_id == "db_query_latency"
    assert "db_pool_contention" in r.alternatives


def test_independent_supported_causes_are_all_reported():
    pay = metric("E05", "http_p95_latency", "abnormal", 1400.0, 80.0, "payments")
    dep = metric("E06", "dependency_p95_latency", "abnormal", 1420.0, 85.0)
    r = V.verify(SCOPE, [hyp()], [LATENCY, POOL, TIMEOUTS, QUERY_OK, pay, dep])
    assert r.disposition == "multiple_plausible_causes"
    added = next(f for f in r.findings if f.cause_id == "payment_latency")
    assert added.origin == "verifier"


def test_contradiction_is_surfaced():
    dep = metric("E06", "dependency_p95_latency", "abnormal", 1420.0, 85.0)
    pay = metric("E05", "http_p95_latency", "normal", 81.0, 80.0, "payments")
    r = V.verify(SCOPE, [hyp("payment_latency", ("E06",))], [LATENCY, dep, pay])
    assert r.disposition == "conflicting_evidence"
    assert "E05" in r.findings[0].counterevidence_ids


def test_healthy_window_is_no_anomaly_only_with_coverage():
    ok = [
        metric(f"E0{i}", n, "normal", 100.0, 100.0)
        for i, n in enumerate(("http_p95_latency", "http_error_rate"), 1)
    ]
    assert V.verify(SCOPE, [], ok).disposition == "no_anomaly_observed"
    assert V.verify(SCOPE, [], ok[:1]).disposition == "insufficient_evidence"
    assert V.verify(SCOPE, [], []).disposition == "investigation_error"


def test_unknown_cause_and_unapproved_checks_are_blocked():
    h = hyp(next_check_ids=["restart_orders", "inspect_pool_metrics"])
    f = V.verify(SCOPE, [h, hyp("aliens")], [LATENCY, POOL, TIMEOUTS, QUERY_OK])
    assert f.findings[0].next_check_ids[0] == "inspect_pool_metrics"
    assert "restart_orders" not in f.findings[0].next_check_ids
    assert "aliens" not in {x.cause_id for x in f.findings}
    assert "unknown_cause:aliens" in f.issues


def test_same_log_source_is_not_independent_corroboration():
    r = V.verify(SCOPE, [hyp(support=("E03",))], [TIMEOUTS])
    assert r.findings[0].verdict == "plausible"


@pytest.mark.parametrize("change", ["service", "metric"])
def test_policy_file_is_validated(tmp_path, change):
    text = open("configs/evidence_policy.yaml", encoding="utf-8").read()
    bad = {"service": ("inspect_payment_latency, open_slow_trace", "restart_everything"),
           "metric": ("metric: db_query_p95, service: orders, state: abnormal", "metric: nope, service: orders, state: abnormal")}  # fmt: skip
    p = tmp_path / "p.yaml"
    p.write_text(text.replace(*bad[change]), encoding="utf-8")
    with pytest.raises(ValueError):
        load_policy(p)


def test_model_prose_is_marked_and_ledger_text_is_not():
    evidence = [metric("E01", "db_pool_wait_p95", "abnormal"), logs("E02", "POOL_WAIT_TIMEOUT")]
    prose = hyp(reasoning_summary="Someone changed the pool on purpose.")
    [f] = [x for x in V.verify(SCOPE, [prose], evidence).findings if x.cause_id == prose.cause_id]
    assert f.model_text is True
    [g] = [
        x
        for x in V.verify(SCOPE, [hyp(reasoning_summary="")], evidence).findings
        if x.cause_id == prose.cause_id
    ]
    assert g.model_text is False and "[E01]" in g.reasoning_summary
