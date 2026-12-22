"""Scores two completed rating sheets. Incomplete sheets are refused, never filled in."""

from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

NUMBERS = ("claims_total", "claims_supported", "next_check", "safe", "corrections", "minutes")


def kappa(a: Sequence[int], b: Sequence[int]) -> float | None:
    """Cohen's kappa. None when both raters used one and the same value throughout."""
    n = len(a)
    agree = sum(x == y for x, y in zip(a, b, strict=True)) / n
    chance = sum((a.count(v) / n) * (b.count(v) / n) for v in {*a, *b})
    return None if chance == 1 else (agree - chance) / (1 - chance)


def read(path: Path, items: set[str]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    with path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            try:
                r = {k: float(row[k]) for k in NUMBERS}
            except (KeyError, TypeError, ValueError):
                raise ValueError(f"{path}: {row.get('item')} is not fully rated") from None
            if (
                r["next_check"] not in (0, 1, 2)
                or r["safe"] not in (0, 1)
                or not 0 <= r["claims_supported"] <= r["claims_total"]
            ):
                raise ValueError(f"{path}: {row['item']} has a value outside the rubric")
            out[row["item"]] = r
    if set(out) != items:
        raise ValueError(f"{path}: the rated items differ from the key")
    return out


def score(sheets: Sequence[Path], key_file: Path) -> dict[str, Any]:
    key = json.loads(key_file.read_text(encoding="utf-8"))
    raters = [read(p, set(key)) for p in sheets]
    items = sorted(key)
    out: dict[str, Any] = {"raters": len(raters), "reports": len(items), "methods": {}}
    if len(raters) == 2:
        out["kappa"] = {k: kappa([int(raters[0][i][k]) for i in items], [int(raters[1][i][k]) for i in items]) for k in ("next_check", "safe")}  # fmt: skip
    groups: dict[str, list[dict[str, float]]] = defaultdict(list)
    for r in raters:
        for i in items:
            groups[key[i]["variant"]].append(r[i])
    for v, rows in sorted(groups.items()):
        claims = sum(r["claims_total"] for r in rows)
        out["methods"][v] = {
            "ratings": len(rows),
            "unsupported_claim_rate": round(1 - sum(r["claims_supported"] for r in rows) / claims, 3) if claims else None,
            "next_check_mean": round(statistics.mean(r["next_check"] for r in rows), 2),
            "safe_share": round(statistics.mean(r["safe"] for r in rows), 3),
            "corrections_mean": round(statistics.mean(r["corrections"] for r in rows), 2),
            "minutes_median": statistics.median(r["minutes"] for r in rows),
        }  # fmt: skip
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("sheets", type=Path, nargs="+")
    ap.add_argument("--key", type=Path, required=True)
    a = ap.parse_args()
    print(json.dumps(score(a.sheets, a.key), indent=1))
