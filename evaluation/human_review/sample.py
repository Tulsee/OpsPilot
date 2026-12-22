"""Prepares a blinded packet of reports for human raters. It creates no ratings."""

from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path
from typing import Any

COLUMNS = ["item", "claims_total", "claims_supported", "next_check", "safe", "corrections", "minutes", "notes"]  # fmt: skip


def sample(reports: list[dict[str, Any]], runs: int, seed: int) -> list[dict[str, Any]]:
    """All methods for the same randomly chosen runs, in random order."""
    rng = random.Random(seed)  # noqa: S311 - reproducible sampling, not security
    chosen = set(rng.sample(ids := sorted({r["run_id"] for r in reports}), min(runs, len(ids))))
    picked = [r for r in reports if r["run_id"] in chosen]
    rng.shuffle(picked)
    return picked


def render(item: str, r: dict[str, Any]) -> str:
    lines = [f"## Report {item}", "", f"Conclusion: {r['disposition'].replace('_', ' ')}", ""]
    for c in r["claims"]:
        cites = ", ".join(c["evidence"]) or "nothing cited"
        lines.append(
            f"- **{c['cause'].replace('_', ' ')}** in {c['component']}: {c['summary']} [{cites}]"
        )
    if not r["claims"]:
        lines.append("- No cause named.")
    lines += ["", "Suggested checks:", ""]
    lines += [f"- {x}" for x in r["checks"]] or ["- none"]
    cited = sorted({i for c in r["claims"] for i in c["evidence"]})
    lines += ["", "Observations cited:", ""]
    lines += [f"- {i}: {r['evidence'].get(i, 'does not exist')}" for i in cited] or ["- none"]
    return "\n".join(lines) + "\n"


def main(source: Path, out: Path, runs: int, seed: int) -> int:
    reports = [json.loads(x) for x in source.read_text(encoding="utf-8").splitlines()]
    picked = sample(reports, runs, seed)
    out.mkdir(parents=True, exist_ok=True)
    if (out / "ratings.csv").exists():
        raise SystemExit(f"{out / 'ratings.csv'} exists already; move it away first")
    names = [f"R{i:03d}" for i in range(1, len(picked) + 1)]
    (out / "packet.md").write_text("\n".join(render(n, r) for n, r in zip(names, picked, strict=True)), encoding="utf-8")  # fmt: skip
    key = {n: {"run_id": r["run_id"], "variant": r["variant"]} for n, r in zip(names, picked, strict=True)}  # fmt: skip
    (out / "key.json").write_text(json.dumps(key, indent=1), encoding="utf-8")
    with (out / "ratings.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        w.writerows([n, *[""] * (len(COLUMNS) - 1)] for n in names)
    return len(picked)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, default=Path("artifacts/experiments/opspilot-benchmark-v1-repeat/test/reports.jsonl"))  # fmt: skip
    ap.add_argument("--out", type=Path, default=Path("var/human_review"))
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    print(f"{main(a.source, a.out, a.runs, a.seed)} reports written to {a.out}")
