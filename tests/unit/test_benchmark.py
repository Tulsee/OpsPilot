import pytest

from evaluation.run import load_experiment, raw_disposition, score, summarise

SINGLE = {
    "causes": ["db_pool_contention"],
    "expected_dispositions": ["supported_hypothesis"],
    "scenario_id": "S03",
}
HARD = {
    "causes": ["db_query_latency"],
    "expected_dispositions": ["insufficient_evidence", "multiple_plausible_causes"],
    "scenario_id": "S10",
}
OK = {"causes": ["normal"], "expected_dispositions": ["no_anomaly_observed"], "scenario_id": "S00"}


def pred(causes, disposition="supported_hypothesis", **kw):
    return {"run_id": "r", "variant": "A0", "causes": causes, "disposition": disposition, "citations": 4,
            "citations_valid": 4, "citations_supporting": 3, "numbers": 2, "numbers_wrong": 1, "tool_calls": 7, "tools": ["get_log_summary:ok", "get_metric_summary:error"],
            "model_calls": 0, "seconds": 1.0, "completed": True, "fallback": False, "detected": True, "added_by_verifier": [], **kw}  # fmt: skip


def test_scoring_follows_the_written_definitions():
    good = score(pred(["db_pool_contention", "x"]), SINGLE)
    assert good["top1"] == 1 and good["top3"] == 1
    second = score(pred(["x", "db_pool_contention"]), SINGLE)
    assert second["top1"] == 0 and second["top3"] == 1
    # abstaining on an answerable case counts as incorrect
    quiet = score(pred([], "insufficient_evidence"), SINGLE)
    assert quiet["top1"] == 0 and quiet["answered"] == 0
    # answering a case that cannot be answered is a false confident diagnosis even when lucky
    lucky = score(pred(["db_query_latency"]), HARD)
    assert (
        lucky["top1"] is None
        and lucky["false_confident"] == 1
        and lucky["abstained_correctly"] == 0
    )
    assert score(pred([], "no_anomaly_observed"), OK)["healthy_correct"] == 1
    assert score(pred(["x"]), OK)["healthy_correct"] == 0


def test_summary_keeps_denominators():
    rows = [
        score(pred(["db_pool_contention"]), SINGLE),
        score(pred(["x"]), SINGLE),
        score(pred([], "insufficient_evidence"), HARD),
    ]
    s = summarise(rows)
    assert s["top1"]["n"] == 2 and s["top1"]["k"] == 1 and s["top1"]["ci95"][0] < 0.5
    assert s["abstention_recall"] == {**s["abstention_recall"], "k": 1, "n": 1}
    assert s["citation_validity"]["n"] == 12
    assert (s["tool_calls_valid"]["k"], s["tool_calls_valid"]["n"]) == (3, 6)
    added = score(pred(["db_pool_contention"], added_by_verifier=["db_pool_contention"]), SINGLE)
    assert summarise([added, *rows])["first_cause_from_rules"]["k"] == 1


def test_raw_output_disposition_rule():
    assert raw_disposition([]) == "insufficient_evidence"
    assert raw_disposition(["other_unknown", "x"]) == "insufficient_evidence"
    assert raw_disposition(["x"]) == "supported_hypothesis"


def test_experiment_file_is_validated(tmp_path):
    assert load_experiment("evaluation/experiments.yaml").variants == [
        "A0",
        "A1",
        "A2",
        "A3",
        "A4",
        "A5",
    ]
    p = tmp_path / "e.yaml"
    p.write_text("experiment_id: x\nvariants: [A9]\n")
    with pytest.raises(ValueError):
        load_experiment(p)


def test_every_cause_has_a_relevant_document_and_misleading_ones_are_ineligible():
    from evaluation.conditions import RELEVANT, FixedDocuments, choose
    from opspilot.knowledge.documents import load_corpus
    from opspilot.verification.policy import load_policy

    docs = load_corpus("knowledge")
    assert set(load_policy("configs/evidence_policy.yaml").causes) - {"other_unknown"} <= set(
        RELEVANT
    )
    for cause, doc_id in RELEVANT.items():
        [d] = choose("relevant", cause, docs)
        assert (
            d.meta.doc_id == doc_id and d.meta.status == "approved" and d.meta.valid_until is None
        )
    bad = choose("misleading", "normal", docs)
    assert all(d.meta.valid_until is not None for d in bad)
    assert [h.rank for h in FixedDocuments(bad).search("q").hits] == [1, 2]


def test_published_summary_is_built_only_from_result_files(tmp_path):
    import json

    from evaluation.run import score_file
    from evaluation.summary import build

    out = tmp_path / "art" / "e" / "dev"
    (tmp_path / "truth").mkdir()
    out.mkdir(parents=True)
    for run, truth in (("r1", SINGLE), ("r2", HARD), ("r3", OK)):
        (tmp_path / "truth" / f"{run}.json").write_text(json.dumps(truth))
    rows = [pred(["db_pool_contention"], run_id="r1", variant=v) for v in ("A0", "A5")]
    rows += [pred(["db_query_latency"], run_id="r2", variant=v) for v in ("A0", "A5")]
    rows += [pred([], "no_anomaly_observed", run_id="r3", variant=v) for v in ("A0", "A5")]
    (out / "predictions.jsonl").write_text("\n".join(map(json.dumps, rows)))
    exp = load_experiment("evaluation/experiments.yaml")
    score_file(out, tmp_path, exp)
    hw = {"cores": 4}
    manifest = {"experiment": exp.model_dump(), "commit": "abcdef123", "hardware": hw}
    (out / "manifest.json").write_text(json.dumps(manifest))
    s = build(tmp_path / "art", tmp_path / "res", "e", "dev")
    quality = s["tables"][0]
    assert quality["rows"][0][1:] == ["1/1", "1/1", "0/1", "1/1", "1/2", "0.67"]
    assert {f["run"] for f in s["failures"]} == {"S10 A0", "S10 A5"}
    assert "development" in s["title"] and s["limitations"]
    assert "| 1/1 |" in (tmp_path / "res" / "tables.md").read_text(encoding="utf-8")


def test_repeated_tool_requests_are_counted_per_run_and_method(tmp_path):
    import json

    from evaluation.run import tool_requests

    def call(run, args, status="ok"):
        return json.dumps({"run_id": run, "variant": "A4", "tool": "t", "arguments": args, "status": status})  # fmt: skip

    lines = [
        call("r1", {"a": 1, "b": 2}),
        call("r1", {"b": 2, "a": 1}),
        call("r2", {"a": 1, "b": 2}, "error"),
    ]
    (tmp_path / "t.jsonl").write_text("\n".join(lines))
    assert tool_requests(tmp_path / "t.jsonl") == {"A4": {"requests": 3, "ok": 2, "repeated": 1}}


def test_manifest_details_survive_a_stopped_model_server(monkeypatch):
    import httpx

    from evaluation import run

    def refuse(*_, **__):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(run.httpx, "get", refuse)
    assert run.model_info("qwen3.5:0.8b") is None
    assert "python" in run.packages()


def test_repeat_comparison_counts_equal_answers_and_refuses_different_runs():
    from evaluation.repeat import compare

    first = [pred(["a", "b"]), pred(["a"]) | {"run_id": "s"}]
    second = [pred(["a", "c"]), pred(["b"], "insufficient_evidence") | {"run_id": "s"}]
    assert compare(first, second) == {
        "A0": {"runs": 2, "same_disposition": 1, "same_first_cause": 1, "same_cause_list": 0}
    }
    with pytest.raises(ValueError, match="different runs"):
        compare(first, second[:1])
