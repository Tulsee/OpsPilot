"""Builds the published summary (dashboard JSON and Markdown tables) from raw result files."""

from __future__ import annotations

import argparse
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

METHODS = {
    "A0": "Fixed playbook, no model",
    "A1": "Model, initial observations",
    "A2": "A1 + runbooks",
    "A3": "Model, playbook tools + runbooks",
    "A4": "Model, adaptive tools, no evidence gate",
    "A5": "Full system: A4 + evidence gate",
}
LIMITATIONS = [
    "All incidents are synthetic and come from one three-service lab with a fixed list of faults.",
    "The evidence policy was written by the same project that wrote the faults, so results of the gated methods are optimistic for unfamiliar systems.",
    "Few independent runs per scenario: intervals are wide and small differences mean little.",
    "One laptop CPU and one small model were measured. No human study was done.",
    "Citation support and numbers are checked by the same rules the evidence gate uses.",
]


def _r(x: dict[str, Any] | None) -> str:
    """k/n with a 95% interval."""
    if not x or not x["n"]:
        return "none"
    text = f"{x['k']:g}/{x['n']}"
    return f"{text} ({x['ci95'][0]:.2f}-{x['ci95'][1]:.2f})" if x["n"] >= 5 else text


def _table(title: str, note: str, columns: list[str], rows: list[list[str]]) -> dict[str, Any]:
    return {"title": title, "note": note, "columns": columns, "rows": rows}


def diagnosis_tables(m: dict[str, Any]) -> list[dict[str, Any]]:
    v = m["variants"]
    out = [
        _table(
            "Diagnosis quality",
            "Counts with 95% Wilson intervals. An abstention on an answerable case counts as wrong. "
            "False confident means claiming one cause for a healthy or undecidable run.",
            ["Method", "Correct first cause", "Correct in top three", "Undecidable handled", "Healthy recognised", "False confident", "Mean over scenarios"],
            [[f"{k} {METHODS[k]}", _r(s["top1"]), _r(s["top3"]), _r(s["abstention_recall"]), _r(s["healthy_correct"]), _r(s["false_confident"]), f"{m['macro'][k]:.2f}"] for k, s in v.items()],
        ),
        _table(
            "Coverage and completion",
            "Coverage is the share of answerable runs where a cause was named. Accuracy when answering counts single-cause runs only.",
            ["Method", "Coverage", "Accuracy when answering", "Finished within budget", "Fell back to the rules", "Tool requests that returned data"],
            [[k, _r(s["coverage"]), _r(s["selective_accuracy"]), _r(s["completion"]), _r(s["fallback_rate"]), _r(s["tool_calls_valid"])] for k, s in v.items()],
        ),
        _table(
            "Evidence and cost",
            "Supporting citations point at an observation that the evidence policy accepts for that cause.",
            ["Method", "Citations that exist", "Citations that support", "Wrong numbers", "First cause added by the rules, not the model", "Tool calls", "Model calls", "Seconds p50 / p95"],
            [[f"{k}", _r(s["citation_validity"]), _r(s["citation_support"]), _r(s["wrong_numbers"]), _r(s["first_cause_from_rules"]) if k != "A0" else "all",
              f"{s['tool_calls_mean']:g}", f"{s['model_calls_mean']:g}", f"{s['seconds_p50']:g} / {s['seconds_p95']:g}"] for k, s in v.items()],
        ),
        _table(
            "Correct result per scenario",
            "Single causes: correct first cause. S09: share of both causes named. S00 and S08: healthy. S10: not claiming one cause.",
            ["Scenario", *v], [[sc, *(row.get(k, "") for k in v)] for sc, row in m["per_scenario"].items()],
        ),
        _table(
            "Paired differences", "Same runs, bootstrap over runs. An interval that includes 0 shows no clear difference.",
            ["Comparison", "Metric", "Runs", "Difference", "95% interval"],
            [[f"{c['a']} - {c['b']}", c["metric"].replace("_", " "), str(c["n"]), f"{c['difference']:+g}", f"{c['ci95'][0]:+g} to {c['ci95'][1]:+g}"] for c in m["comparisons"]],
        ),
    ]  # fmt: skip
    return out


def detection_table(d: dict[str, Any]) -> dict[str, Any]:
    rows = []
    for k, s in d["detectors"].items():
        w = s["window"]
        lo, hi = s["event_recall_ci95"]
        rows.append(
            [k.replace("_", " "), f"{s['detected']}/{s['faults']} ({lo:.2f}-{hi:.2f})", str(s["false_alerts"]), str(s["median_delay_s"]),
             f"{w['precision']:.3f}", f"{w['recall']:.3f}", f"{w['f1']:.3f}", "none" if s["pr_auc"] is None else f"{s['pr_auc']:.3f}"]
        )  # fmt: skip
    note = f"{d['runs']} runs, {d['healthy_service_hours']:g} healthy service-hours. Delay is from fault start to alert. PR-AUC needs a score, so the combined detector has none."
    return _table("Detection", note, ["Detector", "Faults found", "False alerts", "Median delay (s)", "Window precision", "Window recall", "Window F1", "PR-AUC"], rows)  # fmt: skip


def grouping_table(d: dict[str, Any]) -> dict[str, Any]:
    g = d["grouping"]
    rows = [
        ["Pairs of alerts correctly together", str(g["pairs_tp"])],
        ["Pairs wrongly together", str(g["pairs_fp"])],
        ["Pairs wrongly apart", str(g["pairs_fn"])],
        ["Runs with a fault and exactly one incident", f"{g['fault_runs_with_one_incident']}/{g['fault_runs']}"],
        ["Incidents opened in healthy runs", str(g["incidents_in_healthy_runs"])],
    ]  # fmt: skip
    return _table("Alert grouping", g["rule"], ["Measure", "Count"], rows)


def supervised_table(d: dict[str, Any]) -> dict[str, Any]:
    rows = [
        [name, _r(s["top1"]), _r(s["healthy_correct"]), _r(s["claimed_a_cause_when_undecidable"])]
        for name, s in d["splits"].items()
    ]
    u = d["unseen_family_dev"]
    note = (
        f"Exploratory: added after the test runs had been scored. Random forest trained on {d['train_sessions']} sessions. "
        f"When a fault family was left out of training, {u['given_another_cause']} of {u['runs']} such runs got another cause "
        f"and {u['called_normal']} were called normal."
    )
    return _table("Supervised baseline", note, ["Runs", "Correct cause", "Healthy recognised", "Claimed a cause in undecidable runs"], rows)  # fmt: skip


def model_table(d: dict[str, Any]) -> dict[str, Any]:
    rows = []
    for name, s in d["models"].items():
        note = f"{s['answered']}/{d['prompts']}" + (" (stopped: memory)" if s["stopped_for_memory"] else "")  # fmt: skip
        rows.append(
            [name, note, str(s["timeouts"]), _r(s["parsed"]), _r(s["valid_tool_calls"]), _r(s["citations_exist"]), _r(s["citations_support"]), _r(s["first_cause"]),
             f"{s['seconds_p50']} / {s['seconds_p95']}", str(s["model_peak_mb"]), str(s["lowest_free_mb"])]
        )  # fmt: skip
    return _table(
        "Choice of local model",
        "Identical prompts from development runs, one model at a time, output before the evidence gate. Failed answers count as wrong.",
        ["Model", "Prompts answered", "Timeouts", "Valid JSON", "Valid tool calls", "Citations that exist", "Citations that support", "Correct first cause", "Seconds p50 / p95", "Model peak MB", "Lowest free RAM MB"], rows,
    )  # fmt: skip


def retrieval_table(d: dict[str, Any]) -> dict[str, Any]:
    n = next(iter(d.values()))["queries"]
    rows = [[k.replace("_", " "), f"{s['recall5']:.3f}", f"{s['mrr10']:.3f}", f"{s['ndcg10']:.3f}", f"{s['recall5_code']:.3f}", f"{s['recall5_paraphrase']:.3f}", f"{s['p50_ms']:g} / {s['p95_ms']:g}"] for k, s in d.items()]  # fmt: skip
    return _table("Runbook retrieval", f"{n} queries with labelled relevant documents.", ["Method", "Recall@5", "MRR@10", "nDCG@10", "Recall@5, codes", "Recall@5, paraphrases", "ms p50 / p95"], rows)  # fmt: skip


def conditions_table(d: dict[str, Any]) -> dict[str, Any]:
    names = {
        "none": "No runbook", "relevant": "Relevant runbook (chosen from the truth)", "irrelevant": "Irrelevant runbook",
        "misleading": "Withdrawn runbooks (normally blocked)", "partial": "Generic runbook", "pipeline": "Normal retrieval",
    }  # fmt: skip
    rows = [[names[k], _r(s["top1"]), _r(s["top3"]), _r(s["false_confident"]), _r(s["citation_support"])] for k, s in d["conditions"].items()]  # fmt: skip
    return _table("Effect of the runbook on the model", f"{d['runs']} runs, same telemetry and model, ungated output.", ["Guidance", "Correct first cause", "Correct in top three", "False confident", "Citations that support"], rows)  # fmt: skip


def resources_table(d: dict[str, Any]) -> dict[str, Any]:
    rows = [[x["case"], f"{x['wall_s']:g}", str(x["app_peak_rss_mb"]), str(x["ollama_peak_rss_mb"]), str(x["lowest_free_ram_mb"])] for x in d["investigations"]]  # fmt: skip
    h = d["hardware"]
    note = f"{h['cores']} cores, {h['ram_gb']:g} GB RAM, CPU only, model {d['model']}. Server start {d['server_start_s']:g} s, idle {d['idle_rss_mb']} MB."
    return _table("Resources", note, ["Investigation", "Seconds", "App peak MB", "Ollama peak MB", "Lowest free RAM MB"], rows)  # fmt: skip


def markdown(tables: list[dict[str, Any]]) -> str:
    out = ["<!-- generated by evaluation/summary.py; do not edit -->"]
    for t in tables:
        head = "| " + " | ".join(t["columns"]) + " |\n|" + "---|" * len(t["columns"])
        out.append(f"### {t['title']}\n\n{t['note']}\n\n{head}\n" + "\n".join("| " + " | ".join(r) + " |" for r in t["rows"]))  # fmt: skip
    return "\n\n".join(out) + "\n"


def build(artifacts: Path, results: Path, experiment: str, split: str) -> dict[str, Any]:
    results.mkdir(parents=True, exist_ok=True)
    sources = {
        "benchmark": artifacts / experiment / split / "metrics.json",
        "detection": artifacts / "detection" / f"detection_{split}.json",
        "retrieval": artifacts / "retrieval" / f"retrieval_{split}.json",
        "conditions": artifacts / experiment / f"conditions-{split}" / "metrics.json",
        "resources": results / "resources.json",
        "supervised": results / "supervised.json",
        "models": results / "model_selection.json",
    }
    data = {k: json.loads(p.read_text(encoding="utf-8")) for k, p in sources.items() if p.exists()}
    manifest = json.loads((artifacts / experiment / split / "manifest.json").read_text(encoding="utf-8"))  # fmt: skip
    for k in ("benchmark", "detection", "retrieval", "conditions"):
        if k in data:
            shutil.copy(sources[k], results / f"{k}_{split}.json")
    shutil.copy(artifacts / experiment / split / "predictions.jsonl", results / f"predictions_{split}.jsonl")  # fmt: skip
    (results / f"manifest_{split}.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")  # fmt: skip
    tables = diagnosis_tables(data["benchmark"])
    for k, f in (("conditions", conditions_table), ("detection", detection_table), ("retrieval", retrieval_table), ("resources", resources_table), ("models", model_table), ("supervised", supervised_table)):  # fmt: skip
        if k in data:
            tables.append(f(data[k]))
            if k == "detection":
                tables.append(grouping_table(data[k]))
    seen: set[tuple[str, str]] = set()
    failures = []
    for e in data["benchmark"]["errors"]:
        key = (e["variant"], e["scenario"])
        if e["variant"] in ("A0", "A4", "A5") and key not in seen:
            seen.add(key)
            named = ", ".join(e["causes"][:3]) or "no cause"
            failures.append({"run": f"{e['scenario']} {e['variant']}", "text": f"reported {e['disposition'].replace('_', ' ')}: {named}"})  # fmt: skip
    summary = {
        "title": "Frozen benchmark, " + ("held-out test runs" if split == "test" else "development runs"),
        "generated": datetime.now(UTC).strftime("%Y-%m-%d"),
        "facts": [
            f"{data['benchmark']['runs']} independent runs, {len(manifest['experiment']['variants'])} methods, the same evidence cutoff for all.",
            f"Model {manifest['experiment']['llm']['model']} on {manifest['hardware']['cores']} CPU cores, commit {manifest['commit'][:7]}.",
        ],
        "tables": tables, "failures": failures, "limitations": LIMITATIONS,
    }  # fmt: skip
    (results / "summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    (results / "tables.md").write_text(markdown(tables), encoding="utf-8")
    (artifacts / experiment / split / "summary.md").write_text(markdown(tables), encoding="utf-8")
    ranks = artifacts / "retrieval" / f"retrieval_ranks_{split}.jsonl"
    if ranks.exists():
        shutil.copy(ranks, results / ranks.name)
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["dev", "test"], default="test")
    ap.add_argument("--experiment", default="opspilot-benchmark-v1")
    ap.add_argument("--results", type=Path, default=Path("evaluation/results"))
    a = ap.parse_args()
    build(Path("artifacts/experiments"), a.results, a.experiment, a.split)
    print((a.results / "tables.md").read_text(encoding="utf-8"))
