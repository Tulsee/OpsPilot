"""Optional supervised baseline: a random forest that maps telemetry features to a fault family.

Fitted on TRAIN sessions, one row per session, so windows of one session never appear on both
sides. It was added after the test split had been scored, so its test result is exploratory.
It is an offline comparison and is not used by the application.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.ensemble import RandomForestClassifier

from evaluation.detection import _alerts, feature_rows, truth_for
from evaluation.metrics import wilson
from evaluation.run import HEALTHY_LENGTH, HEALTHY_OFFSET
from evaluation.splits import load_split, validate_split
from opspilot.detection.config import load_detection_config
from opspilot.detection.features import FeatureRow
from opspilot.detection.rules import RuleDetector

NAMES = ("requests_per_second", "error_rate", "p95_ms", "dependency_error_rate", "dependency_p95_ms",
         "pool_wait_p95_ms", "query_p95_ms", "queue_p95_ms", "error_template_count", "coverage", "change_age_seconds")  # fmt: skip
SERVICES = ("gateway", "orders", "payments")
MISSING = -1.0  # trees can split on it, so "not measured" stays distinguishable from zero


def session_vector(rows: Sequence[FeatureRow], cfg: Any) -> list[float]:
    """What was visible in the same evidence window that the other methods use."""
    alerts = [a for a in _alerts(RuleDetector(cfg), rows[0].run_id, rows, cfg)]
    first = min((a.start for a in alerts), default=None)
    begin = rows[0].start.timestamp() + HEALTHY_OFFSET if first is None else first
    end = begin + HEALTHY_LENGTH
    out = [float(first is not None)]
    for service in SERVICES:
        mine = [r for r in rows if r.service == service]
        inside = [r for r in mine if r.start.timestamp() >= begin - 1 and r.end.timestamp() <= end]
        for name in NAMES:
            values = [v for r in inside if (v := r.get(name)) is not None]
            out.append(statistics.median(values) if values else MISSING)
    return out


def label(truth: dict[str, Any]) -> str:
    return "+".join(sorted(truth["causes"]))


def evaluate(data_root: Path) -> dict[str, Any]:
    cfg = load_detection_config("configs/detection.yaml")
    split = load_split(data_root / "manifests" / "split.json")
    validate_split(split, data_root)
    everything = [r for name in ("train", "dev", "test") for r in split.runs[name]]
    rows = feature_rows(everything, data_root)
    truth = {r: truth_for(r, data_root) for r in everything}
    x = {r: session_vector(rows[r], cfg) for r in everything}

    def fit(runs: Sequence[str]) -> RandomForestClassifier:
        model = RandomForestClassifier(n_estimators=300, random_state=42, n_jobs=2)
        return model.fit(np.array([x[r] for r in runs]), [label(truth[r]) for r in runs])

    model = fit(split.runs["train"])
    out: dict[str, Any] = {
        "train_sessions": len(split.runs["train"]),
        "classes": len(model.classes_),
        "splits": {},
    }
    for name in ("dev", "test"):
        runs = split.runs[name]
        predicted = dict(zip(runs, model.predict(np.array([x[r] for r in runs])), strict=True))
        single = [r for r in runs if len(truth[r]["causes"]) == 1 and truth[r]["causes"] != ["normal"]
                  and "supported_hypothesis" in truth[r]["expected_dispositions"]]  # fmt: skip
        hidden = [r for r in runs if "supported_hypothesis" not in truth[r]["expected_dispositions"]
                  and truth[r]["causes"] != ["normal"]]  # fmt: skip
        healthy = [r for r in runs if truth[r]["causes"] == ["normal"]]
        hits = sum(predicted[r] == label(truth[r]) for r in single)
        out["splits"][name] = {
            "top1": {"k": hits, "n": len(single), "ci95": wilson(hits, len(single))},
            "healthy_correct": {"k": sum(predicted[r] == "normal" for r in healthy), "n": len(healthy)},
            # it has no way to say "I cannot tell", so every hidden-cause run gets a confident label
            "claimed_a_cause_when_undecidable": {"k": sum(predicted[r] != "normal" for r in hidden), "n": len(hidden)},
        }  # fmt: skip
    # a fault family that was absent from training can only be mislabelled
    families = sorted({label(truth[r]) for r in split.runs["train"]} - {"normal"})
    unseen = {"runs": 0, "called_normal": 0, "given_another_cause": 0}
    for family in families:
        partial = fit([r for r in split.runs["train"] if label(truth[r]) != family])
        for r in (r for r in split.runs["dev"] if label(truth[r]) == family):
            guess = partial.predict(np.array([x[r]]))[0]
            unseen["runs"] += 1
            unseen["called_normal" if guess == "normal" else "given_another_cause"] += 1
    out["unseen_family_dev"] = unseen
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, default=Path("data"))
    ap.add_argument("--out", type=Path, default=Path("evaluation/results/supervised.json"))
    a = ap.parse_args()
    text = json.dumps(evaluate(a.data_root), indent=1)
    a.out.write_text(text + "\n", encoding="utf-8")
    print(text)
