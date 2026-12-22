"""Alert grouping quality: do alerts of one fault end up in one incident, and only those?"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Mapping, Sequence
from itertools import combinations
from pathlib import Path
from typing import Any

from sqlalchemy import select

from evaluation.metrics import prf
from opspilot.catalog import load_catalog
from opspilot.detection.config import load_detection_config
from opspilot.detection.features import FeatureRow
from opspilot.detection.replay import replay_run
from opspilot.detection.rules import RuleDetector
from opspilot.storage import models as m
from opspilot.storage.db import create_db_engine, migrate, session_scope


def pair_counts(alerts: Sequence[tuple[str, frozenset[int]]]) -> tuple[int, int, int]:
    """Alerts as (incident, faults they overlap). Two alerts belong together if they share a fault."""
    tp = fp = fn = 0
    for (g1, f1), (g2, f2) in combinations(alerts, 2):
        together, same = bool(f1 & f2), g1 == g2
        tp += together and same
        fp += same and not together
        fn += together and not same
    return tp, fp, fn


def evaluate_grouping(
    rows: Mapping[str, Sequence[FeatureRow]], faults: Mapping[str, Sequence[Any]], grace_s: float
) -> dict[str, Any]:
    cfg, catalog = (
        load_detection_config("configs/detection.yaml"),
        load_catalog("configs/services.yaml"),
    )
    totals, incidents_per_fault_run, healthy_incidents = [0, 0, 0], [], 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        template = Path(tmp) / "t.db"
        migrate(f"sqlite:///{template.as_posix()}")
        for run, windows in rows.items():
            path = Path(tmp) / f"{run}.db"
            shutil.copy(template, path)
            engine = create_db_engine(f"sqlite:///{path.as_posix()}")
            with session_scope(engine) as s:
                s.add(m.IngestionRun(run_id=run, environment=catalog.environment, source_kind="synthetic_lab",
                                     manifest_sha256="x", status="complete", cursor={}, counts={}, created_us=1))  # fmt: skip
            replay_run(engine, catalog, run, [RuleDetector(cfg)], cfg, windows)
            with session_scope(engine) as s:
                q = select(m.IncidentAlert.incident_id, m.Alert).join(
                    m.Alert, m.Alert.alert_id == m.IncidentAlert.alert_id
                )
                found = [(i, a.start_us / 1e6, a.end_us / 1e6) for i, a in s.execute(q)]
            engine.dispose()
            spans = list(faults[run])
            alerts = [
                (i, frozenset(n for n, f in enumerate(spans) if a < f.end + grace_s and b > f.start))
                for i, a, b in found
            ]  # fmt: skip
            totals = [x + y for x, y in zip(totals, pair_counts(alerts), strict=True)]
            n = len({i for i, _ in alerts})
            if spans:
                incidents_per_fault_run.append(n)
            else:
                healthy_incidents += n
    p, r, f1 = prf(*totals)
    return {
        "pairs_tp": totals[0], "pairs_fp": totals[1], "pairs_fn": totals[2], "precision": p, "recall": r, "f1": f1,
        "fault_runs": len(incidents_per_fault_run),
        "fault_runs_with_one_incident": sum(n == 1 for n in incidents_per_fault_run),
        "incidents_in_healthy_runs": healthy_incidents,
        "rule": "Two alerts belong together when both overlap the same injected fault.",
    }  # fmt: skip
