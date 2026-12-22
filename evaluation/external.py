"""Log-template check on public Loghub samples. Reported apart from the incident benchmark.

These samples carry parsing labels (and, for BGL, per-line alert tags). They have no incident
causes, so they say nothing about diagnosis. The files are downloaded to a git-ignored folder
and are not redistributed; messages are redacted before anything else reads them.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

from opspilot.ingestion.manifest import sha256_file
from opspilot.ingestion.sanitize import redact
from opspilot.ingestion.templates import UNKNOWN, LogTemplater

SOURCE = "https://raw.githubusercontent.com/logpai/loghub/master/{0}/{0}_2k.log_structured.csv"
SAMPLES = {
    "HDFS": "729df59774e3dde934044028546d2a55d5e3d4370b9d12fcebbe4c087b2bf7b4",
    "BGL": "3fe74103c0b02a28514534e2a47257a3f770135ca61afd425bbd3b9d6a31fe26",
    "OpenSSH": "c0996a11545f4b94b435993760afa441a9e373f7bfc9e787afdb8e62f65acb4f",
}


def grouping_accuracy(truth: Sequence[str], predicted: Sequence[str]) -> float:
    """Share of messages whose predicted group holds exactly the messages of their true group."""
    a: dict[str, set[int]] = defaultdict(set)
    b: dict[str, set[int]] = defaultdict(set)
    for i, (t, p) in enumerate(zip(truth, predicted, strict=True)):
        a[t].add(i)
        b[p].add(i)
    return sum(a[t] == b[p] for t, p in zip(truth, predicted, strict=True)) / len(truth)


def evaluate_file(name: str, path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    messages = [redact(r["Content"]) for r in rows]
    truth = [r["EventId"] for r in rows]
    whole = LogTemplater.fit(messages)
    predicted = [whole.template_id(x) for x in messages]
    half = len(rows) // 2
    later = LogTemplater.fit(messages[:half])
    unseen = [later.template_id(x) == UNKNOWN for x in messages[half:]]
    known_events = set(truth[:half])
    result: dict[str, Any] = {
        "dataset": name, "messages": len(rows),
        "messages_redacted": sum(m != r["Content"] for m, r in zip(messages, rows, strict=True)),
        "true_templates": len(set(truth)), "mined_templates": len(set(predicted)),
        "grouping_accuracy": round(grouping_accuracy(truth, predicted), 4),
        "second_half_unknown": sum(unseen), "second_half": len(unseen),
        "second_half_truly_new": sum(t not in known_events for t in truth[half:]),
    }  # fmt: skip
    if "Label" in rows[0]:
        normal = [i for i, r in enumerate(rows) if r["Label"] == "-"]
        alert = [i for i, r in enumerate(rows) if r["Label"] != "-"]
        fit, held = normal[: len(normal) // 2], normal[len(normal) // 2 :]
        miner = LogTemplater.fit(messages[i] for i in fit)
        result["novelty"] = {
            "alert_lines": len(alert),
            "alert_unknown": sum(miner.template_id(messages[i]) == UNKNOWN for i in alert),
            "normal_lines": len(held),
            "normal_unknown": sum(miner.template_id(messages[i]) == UNKNOWN for i in held),
        }
    return result


def fetch(name: str, folder: Path) -> Path:
    path = folder / name / f"{name}_2k.log_structured.csv"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        r = httpx.get(SOURCE.format(name), timeout=60)
        r.raise_for_status()
        path.write_bytes(r.content)
    if sha256_file(path) != SAMPLES[name]:
        raise ValueError(f"{path} differs from the evaluated version")
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", type=Path, default=Path("var/external"))
    ap.add_argument("--out", type=Path, default=Path("evaluation/results/external.json"))
    a = ap.parse_args()
    results = [evaluate_file(n, fetch(n, a.folder)) for n in SAMPLES]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=1))
