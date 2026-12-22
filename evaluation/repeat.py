"""Compare two evaluations of the same runs with the same settings: how much does the answer change?

uv run python -m evaluation.repeat FIRST_FOLDER REPEAT_FOLDER --output evaluation/results/repeat_test.json
"""

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any


def rows(folder: Path, name: str) -> list[dict[str, Any]]:
    with (folder / name).open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def compare(first: list[dict[str, Any]], repeat: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Per variant, how many runs got the same answer twice."""
    before = {(row["run_id"], row["variant"]): row for row in first}
    after = {(row["run_id"], row["variant"]): row for row in repeat}
    if before.keys() != after.keys():
        raise ValueError("the two evaluations cover different runs or variants")
    result: dict[str, Counter[str]] = {}
    for key, a in before.items():
        b = after[key]
        counts = result.setdefault(
            key[1], Counter(runs=0, same_disposition=0, same_first_cause=0, same_cause_list=0)
        )
        counts["runs"] += 1
        counts["same_disposition"] += a["disposition"] == b["disposition"]
        counts["same_first_cause"] += a["causes"][:1] == b["causes"][:1]
        counts["same_cause_list"] += a["causes"] == b["causes"]
    return {variant: dict(counts) for variant, counts in sorted(result.items())}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("repeat", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    manifests = [
        json.loads((folder / "manifest.json").read_text("utf-8"))
        for folder in (args.first, args.repeat)
    ]
    settings = [
        {k: v for k, v in m["experiment"].items() if k != "experiment_id"} for m in manifests
    ]
    if settings[0] != settings[1]:
        raise SystemExit("the two evaluations used different settings")
    result = {
        "commits": [m["commit"] for m in manifests],
        "agreement": compare(
            rows(args.first, "predictions.jsonl"), rows(args.repeat, "predictions.jsonl")
        ),
        "metrics": {
            name: json.loads((folder / "metrics.json").read_text("utf-8"))
            for name, folder in (("first", args.first), ("repeat", args.repeat))
        },
    }
    text = json.dumps(result, indent=1)
    if args.output:
        args.output.write_text(text + "\n", "utf-8")
    print(json.dumps(result["agreement"], indent=1))


if __name__ == "__main__":
    main()
