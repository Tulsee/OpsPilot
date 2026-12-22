import json

from evaluation.model_selection import judge, summarise

DIAG = {"id": "d", "kind": "diagnose", "evidence_ids": ["E01", "E02"], "support": {"payment_latency": ["E01"]},
        "causes": ["payment_latency"], "single": True}  # fmt: skip
PLAN = {"id": "p", "kind": "plan", "services": ["orders"]}


def test_citations_must_exist_and_support_the_named_cause():
    raw = {"hypotheses": [{"cause_id": "payment_latency", "affected_component": "payments", "supporting_evidence_ids": ["E01", "E02", "E99"]}]}  # fmt: skip
    r = judge(DIAG, json.dumps(raw))
    assert (r["cites"], r["cites_exist"], r["cites_support"], r["first"], r["top3"]) == (
        3,
        2,
        1,
        1,
        1,
    )


def test_unparseable_answers_count_as_wrong():
    assert judge(DIAG, "not json") == {"parsed": 0, "first": 0, "top3": 0}
    assert judge(PLAN, "") == {"parsed": 0}


def test_a_tool_call_needs_a_known_service_and_its_metric():
    calls = [{"tool": "get_log_summary", "service": "orders"}, {"tool": "get_log_summary", "service": "billing"},
             {"tool": "get_metric_summary", "service": "orders"}]  # fmt: skip
    assert judge(PLAN, json.dumps({"calls": calls})) == {"parsed": 1, "calls": 3, "calls_valid": 1}


def test_timeouts_stay_in_the_denominator():
    row = {"id": "d", "kind": "diagnose", "error": "model_timeout", "raw": "", "seconds": 180, "free_mb": 900, "rss_mb": 1}  # fmt: skip
    s = summarise([DIAG], [row], {})
    assert s["parsed"]["n"] == 1 and s["first_cause"] == {"k": 0, "n": 1, "ci95": [0.0, 0.793]}
    assert s["timeouts"] == 1 and s["seconds_p50"] is None
