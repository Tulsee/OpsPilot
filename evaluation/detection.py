"""D1-D4 detector comparison at window and event level."""

from __future__ import annotations

import argparse
import hashlib
import json
import pickle
import shutil
import statistics
import tempfile
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evaluation.grouping import evaluate_grouping
from evaluation.metrics import average_precision, curve, paired_bootstrap, prf, wilson
from evaluation.splits import load_split, validate_split
from opspilot.catalog import load_catalog
from opspilot.detection.config import load_detection_config
from opspilot.detection.features import FeatureRow
from opspilot.detection.isolation_forest import CombinedDetector, IsolationForestDetector
from opspilot.detection.replay import PersistenceFilter, build_features
from opspilot.detection.robust import RobustDetector
from opspilot.detection.rules import RuleDetector, enough_data
from opspilot.ingestion.manifest import sha256_file
from opspilot.ingestion.pipeline import ingest_manifest
from opspilot.storage.db import create_db_engine, migrate
from opspilot.telemetry.repository import TelemetryRepository
from opspilot.timeutil import parse_iso

GRACE_S = 120  # an alert may be raised this long after the fault clears

# services on which each fault is observable
VISIBLE = {
    "payment_latency": {"payments", "orders", "gateway"},
    "payment_errors": {"payments", "orders", "gateway"},
}
DEFAULT_VISIBLE = {"orders", "gateway"}


@dataclass(frozen=True)
class FaultSpan:
    run: str
    services: set[str]
    start: float
    end: float


@dataclass(frozen=True)
class AlertSpan:
    run: str
    service: str
    start: float
    end: float
    raised: float


def window_counts(truth: Sequence[bool], pred: Sequence[bool]) -> tuple[int, int, int]:
    pairs = list(zip(truth, pred, strict=True))
    return (
        sum(t and p for t, p in pairs),
        sum(p and not t for t, p in pairs),
        sum(t and not p for t, p in pairs),
    )


def event_metrics(
    faults: Sequence[FaultSpan], alerts: Sequence[AlertSpan], healthy_hours: float
) -> dict[str, Any]:
    """One-to-one greedy matching; an alert matches at most one fault."""
    free, matched, delays = sorted(alerts, key=lambda a: a.raised), set(), []
    detected = 0
    for f in faults:
        for i, a in enumerate(free):
            if i not in matched and _overlaps(f, a):
                matched.add(i)
                detected += 1
                delays.append(a.raised - f.start)
                break
    false = sum(1 for a in free if not any(_overlaps(f, a) for f in faults))
    return {
        "faults": len(faults),
        "detected": detected,
        "event_recall_ci95": wilson(detected, len(faults)),
        "false_alerts": false,
        "false_alerts_per_healthy_hour": round(false / healthy_hours, 3) if healthy_hours else None,
        "median_delay_s": round(statistics.median(delays), 1) if delays else None,
    }


def _overlaps(f: FaultSpan, a: AlertSpan) -> bool:
    return (
        f.run == a.run and a.service in f.services and a.start < f.end + GRACE_S and a.end > f.start
    )


# -- feature cache ----------------------------------------------------------


def _featurise(job: tuple[str, str, str]) -> str:
    run, data_root, target = job
    out = Path(target)
    if out.exists():
        return run
    catalog = load_catalog("configs/services.yaml")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = Path(tmp) / "run.db"
        shutil.copy(Path(target).parent / "template.db", db)
        engine = create_db_engine(f"sqlite:///{db.as_posix()}")
        root = Path(data_root)
        ingest_manifest(engine, root / "manifests" / f"{run}.json", root, catalog)
        rows = build_features(TelemetryRepository(engine), catalog, run)
        engine.dispose()
    out.write_bytes(pickle.dumps(rows))
    return run


def feature_rows(
    runs: Sequence[str], data_root: Path, workers: int = 3
) -> dict[str, list[FeatureRow]]:
    """Feature rows per run, cached under data/processed (locally generated files only)."""
    code = hashlib.sha256()
    for mod in ("detection/features.py", "telemetry/repository.py", "detection/replay.py"):
        code.update(Path("src/opspilot", mod).read_bytes())
    cache = data_root / "processed" / f"features-{code.hexdigest()[:10]}"
    cache.mkdir(parents=True, exist_ok=True)
    if not (cache / "template.db").exists():
        migrate(f"sqlite:///{(cache / 'template.db').as_posix()}")
    jobs = []
    for run in runs:
        digest = sha256_file(data_root / "manifests" / f"{run}.json")[:12]
        jobs.append((run, str(data_root), str(cache / f"{run}-{digest}.pickle")))
    if any(not Path(j[2]).exists() for j in jobs):
        with ProcessPoolExecutor(workers) as pool:
            list(pool.map(_featurise, jobs))
    return {j[0]: pickle.loads(Path(j[2]).read_bytes()) for j in jobs}  # noqa: S301


def truth_for(run: str, data_root: Path) -> dict[str, Any]:
    return json.loads((data_root / "truth" / f"{run}.json").read_text(encoding="utf-8"))


def faults_of(truth: dict[str, Any]) -> list[FaultSpan]:
    return [
        FaultSpan(
            truth["run_id"], VISIBLE.get(f["cause"], DEFAULT_VISIBLE),
            parse_iso(f["start_utc"]).timestamp(), parse_iso(f["end_utc"]).timestamp(),
        )
        for f in truth["faults"]
    ]  # fmt: skip


def train(data_root: Path, model_dir: Path) -> tuple[RobustDetector, IsolationForestDetector]:
    """Fit on healthy TRAIN sessions, calibrate on healthy DEV sessions."""
    cfg = load_detection_config("configs/detection.yaml")
    split = load_split(data_root / "manifests" / "split.json")
    validate_split(split, data_root)
    healthy = {
        name: [r for r in split.runs[name] if truth_for(r, data_root)["causes"] == ["normal"]]
        for name in ("train", "dev")
    }
    rows = feature_rows([*healthy["train"], *healthy["dev"]], data_root)
    flat = {k: [w for r in v for w in rows[r]] for k, v in healthy.items()}
    digest = hashlib.sha256("".join(sorted(healthy["train"])).encode()).hexdigest()
    robust = RobustDetector.fit([w for w in flat["train"] if enough_data(w, cfg)], cfg)
    forest = IsolationForestDetector.fit(flat["train"], flat["dev"], cfg, 42, digest)
    forest.save(model_dir)
    return robust, forest


def _alerts(detector: Any, run: str, rows: Sequence[FeatureRow], cfg: Any) -> list[AlertSpan]:
    persistence = PersistenceFilter(cfg)
    spans: dict[tuple[str, str, float], AlertSpan] = {}
    for row in rows:
        for f, start in persistence.step(row.service, detector.detect(row)):
            key = (row.service, f.signal, start.timestamp())
            raised = (
                spans[key].raised if key in spans else row.end.timestamp() + cfg.lateness_seconds
            )
            spans[key] = AlertSpan(run, row.service, start.timestamp(), row.end.timestamp(), raised)
    # signals of one service in one episode count as a single deduplicated event
    merged: list[AlertSpan] = []
    for a in sorted(spans.values(), key=lambda x: (x.service, x.start)):
        last = merged[-1] if merged else None
        if last and last.service == a.service and a.start <= last.end + cfg.correlation_gap_seconds:
            merged[-1] = AlertSpan(
                run, a.service, last.start, max(last.end, a.end), min(last.raised, a.raised)
            )
        else:
            merged.append(a)
    return merged


def thinned(points: list[tuple[float, float]], steps: int = 60) -> list[list[float]]:
    """For drawing only: the first point in each small step of recall, and the last one."""
    first: dict[int, tuple[float, float]] = {}
    for p in points:
        first.setdefault(int(p[0] * steps), p)
    return [[round(r, 4), round(p, 4)] for r, p in [*first.values(), points[-1]]]


def window_score(name: str, row: FeatureRow, rules: Any, robust: Any, forest: Any) -> float:
    """Continuous score behind each detector's yes/no answer. Higher is more abnormal."""
    cfg = rules.cfg
    if name == "D1_rules":  # distance to the nearest threshold
        ratios = [
            v / max(r.absolute, r.ratio * cfg.healthy_reference.get(row.service, {}).get(r.feature, 0.0))
            for r in cfg.rules if (v := row.get(r.feature)) is not None
        ]  # fmt: skip
        return max(ratios, default=0.0)
    if name == "D2_robust":
        zs = [robust.z(row, s.feature, s.min_scale) for s in cfg.robust.features.values()]
        return max((z for z in zs if z is not None), default=0.0)
    # each service has its own limit, so only the distance to it can be compared between services
    return float(forest.score(row) - forest.threshold[row.service])


def evaluate(split_name: str, data_root: Path, out: Path) -> dict[str, Any]:
    cfg = load_detection_config("configs/detection.yaml")
    robust, forest = train(data_root, Path("artifacts/models"))
    rules = RuleDetector(cfg)
    detectors = {
        "D1_rules": rules,
        "D2_robust": robust,
        "D3_isolation_forest": forest,
        "D4_rules_plus_forest": CombinedDetector([rules, forest]),
    }
    runs = load_split(data_root / "manifests" / "split.json").runs[split_name]
    rows, truths = feature_rows(runs, data_root), {r: truth_for(r, data_root) for r in runs}
    faults = [f for r in runs for f in faults_of(truths[r])]
    healthy_hours = sum(
        len(rows[r]) * cfg.window_seconds / 3600 for r in runs if truths[r]["causes"] == ["normal"]
    )
    summary: dict[str, Any] = {}
    per_run: dict[str, list[float]] = {}
    d: Any
    for name, d in detectors.items():
        truth_flags, pred = [], []
        alerts: list[AlertSpan] = []
        hits = []
        scenario: dict[str, list[int]] = {}
        scores: list[float] = []
        ranked = name != "D4_rules_plus_forest"  # a union of two yes/no answers has no single score
        for r in runs:
            mine = _alerts(d, r, rows[r], cfg)
            alerts += mine
            fs = faults_of(truths[r])
            found = event_metrics(fs, mine, 0)["detected"]
            if fs:
                hits.append(found / len(fs))
                s = scenario.setdefault(truths[r]["scenario_id"], [0, 0])
                s[0] += found
                s[1] += len(fs)
            for w in rows[r]:
                if not enough_data(w, cfg):
                    continue  # excluded: missing windows are a data-quality question
                a, b = w.start.timestamp(), w.end.timestamp()
                overlap = [min(b, f.end) - max(a, f.start) for f in fs if w.service in f.services]
                if any(0 < o < 30 for o in overlap):
                    continue  # excluded: ambiguous boundary window
                truth_flags.append(any(o >= 30 for o in overlap))
                if ranked:
                    scores.append(window_score(name, w, rules, robust, forest))
                pred.append(any(x.family == "application" for x in d.detect(w)))
        tp, fp, fn = window_counts(truth_flags, pred)
        p, rec, f1 = prf(tp, fp, fn)
        summary[name] = {
            **event_metrics(faults, alerts, healthy_hours),
            "window": {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": rec, "f1": f1},
            "pr_auc": round(average_precision(truth_flags, scores), 4) if ranked else None,
            "positive_windows": [sum(truth_flags), len(truth_flags)],
            "curve": thinned(curve(truth_flags, scores)) if ranked else None,
            "per_scenario": {k: f"{v[0]}/{v[1]}" for k, v in sorted(scenario.items())},
        }
        per_run[name] = hits
    base = per_run["D1_rules"]
    for name in list(detectors)[1:]:
        summary[name]["event_recall_minus_rules"] = paired_bootstrap(per_run[name], base)
    doc = {
        "split": split_name,
        "runs": len(runs),
        "healthy_service_hours": round(healthy_hours, 2),
        "detectors": summary,
        "grouping": evaluate_grouping(rows, {r: faults_of(truths[r]) for r in runs}, GRACE_S),
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / f"detection_{split_name}.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return doc


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["dev", "test"], default="dev")
    ap.add_argument("--data-root", type=Path, default=Path("data"))
    ap.add_argument("--out", type=Path, default=Path("artifacts/experiments/detection"))
    args = ap.parse_args()
    print(json.dumps(evaluate(args.split, args.data_root, args.out), indent=1))
