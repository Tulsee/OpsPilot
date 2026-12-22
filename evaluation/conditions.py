"""Controlled retrieval conditions: telemetry and model fixed, only the guidance changes.

"relevant" picks the document from the ground truth, so it is an oracle condition. "misleading"
deliberately presents withdrawn or expired documents that the normal eligibility filter blocks.
Both are offline manipulations and exist only here.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

from evaluation.run import (
    Bench,
    _truth,
    compare,
    fixed_run,
    interleaved,
    load_experiment,
    score,
    summarise,
)
from evaluation.splits import load_split
from opspilot.knowledge.documents import KnowledgeDocument, load_corpus
from opspilot.knowledge.index import Hit, SearchResult

RELEVANT = {
    "payment_latency": "runbook-dependency-latency",
    "payment_errors": "runbook-dependency-errors",
    "db_pool_contention": "runbook-db-pool",
    "db_query_latency": "runbook-slow-query",
    "application_regression": "runbook-release-regression",
    "traffic_queueing": "runbook-queueing",
    "telemetry_missing": "runbook-telemetry-gap",
    "normal": "runbook-healthy-burst",
}
CONDITIONS = ("none", "relevant", "irrelevant", "misleading", "partial", "pipeline")


def choose(condition: str, cause: str, docs: list[KnowledgeDocument]) -> list[KnowledgeDocument]:
    def pick(doc_id: str, current: bool = True) -> list[KnowledgeDocument]:
        found = sorted((d for d in docs if d.meta.doc_id == doc_id), key=lambda d: d.meta.revision)
        return [found[-1] if current else found[0]]

    if condition == "relevant":
        return pick(RELEVANT[cause])
    if condition == "irrelevant":
        return pick("runbook-memory-pressure")
    if condition == "partial":
        return pick("runbook-evidence-collection")
    if condition == "misleading":
        return pick("runbook-db-pool", current=False) + pick("runbook-orders-fast-restart")
    raise ValueError(condition)


class FixedDocuments:
    """Stands in for the index and returns the given documents without eligibility checks."""

    def __init__(self, docs: list[KnowledgeDocument]) -> None:
        self.docs = docs

    def search(self, query: str, *_: Any, **__: Any) -> SearchResult:
        hits = [
            Hit(
                f"fixed-{d.meta.doc_id}-r{d.meta.revision}", d.meta.doc_id, d.meta.revision, d.title,
                "all", " ".join(s.text for s in d.sections), d.checksum, d.meta.source,
                list(d.meta.services), str(d.meta.valid_from), None, n, 0.0, None, None,
            )
            for n, d in enumerate(self.docs, 1)
        ]  # fmt: skip
        return SearchResult(query, "controlled-condition", len(hits), hits)


def main(split: str, limit: int | None, data_root: Path = Path("data")) -> dict[str, Any]:
    exp = load_experiment("evaluation/experiments.yaml")
    runs = interleaved(load_split(data_root / "manifests/split.json").runs[split], data_root)[
        :limit
    ]
    docs = load_corpus("knowledge")
    out = Path("artifacts/experiments") / exp.experiment_id / f"conditions-{split}"
    out.mkdir(parents=True, exist_ok=True)
    log = out / "predictions.jsonl"
    lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    rows = [json.loads(x) for x in lines]
    done = {r["run_id"] for r in rows}
    bench = Bench(exp, data_root, Path("var/bench") / f"conditions-{split}")
    for n, run_id in enumerate(runs, 1):
        if run_id in done:
            continue
        cause = _truth(data_root, run_id)["causes"][0]
        fresh = []
        with bench.opened(run_id) as (rt, inc, detected):
            pipeline = rt.steps.registry.index
            for c in CONDITIONS:
                if c not in ("none", "pipeline"):
                    rt.steps.registry.index = FixedDocuments(choose(c, cause, docs))  # type: ignore[assignment]
                else:
                    rt.steps.registry.index = pipeline
                inv = bench.investigate(rt, inc, detected, "agentic")
                started = time.perf_counter()
                state = fixed_run(rt.steps, inv, guidance=c != "none", follow_up=False)
                seconds = round(time.perf_counter() - started, 2)
                record = bench._record(rt, inv, state, False)
                del (
                    record["trace"],
                    record["report"],
                )  # telemetry calls are identical in every condition
                fresh.append({"run_id": run_id, "variant": c, "detected": detected, **record, "seconds": seconds})  # fmt: skip
            rt.steps.registry.index = pipeline
        rows += fresh
        with log.open("a", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(r) + "\n" for r in fresh)
        print(f"{n}/{len(runs)} {run_id}", flush=True)
    scored = [score(r, _truth(data_root, r["run_id"])) for r in rows]
    result = {
        "split": split, "runs": len({r["run_id"] for r in rows}),
        "conditions": {c: summarise([r for r in scored if r["variant"] == c]) for c in CONDITIONS},
        "against_none": [
            x for c in CONDITIONS[1:] for k in ("top1", "top3", "false_confident")
            if (x := compare(scored, c, "none", k, exp.seed))
        ],
    }  # fmt: skip
    (out / "metrics.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["dev", "test"], default="dev")
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    main(a.split, a.limit)
