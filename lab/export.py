"""Writes a session: telemetry under raw/, ground truth under truth/ (evaluator-only)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

from lab.runner import Session
from opspilot.ingestion.manifest import Kind, write_manifest


def _jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")


def write_session(session: Session, data_root: Path) -> Path:
    run_dir = data_root / "raw" / session.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    files: dict[Kind, str] = {}
    kinds: list[tuple[Kind, list[dict[str, Any]]]] = [
        ("logs", session.logs),
        ("spans", session.spans),
        ("changes", session.changes),
    ]
    for kind, rows in kinds:
        files[kind] = f"{kind}.jsonl"
        _jsonl(run_dir / files[kind], rows)
    metrics = pd.DataFrame(session.metrics)
    metrics["labels"] = metrics["labels"].map(lambda d: json.dumps(d, sort_keys=True))
    metrics.to_parquet(run_dir / "metrics.parquet", index=False)
    files["metrics"] = "metrics.parquet"
    truth_dir = data_root / "truth"
    truth_dir.mkdir(parents=True, exist_ok=True)
    (truth_dir / f"{session.run_id}.json").write_text(
        json.dumps(session.truth, indent=2) + "\n", encoding="utf-8"
    )
    return write_manifest(data_root, session.run_id, "local-demo", "synthetic_lab", files)
