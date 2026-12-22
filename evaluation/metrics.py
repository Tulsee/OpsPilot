"""Small, explicit metric definitions with stated denominators."""

from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence


def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = successes / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


def prf(tp: int, fp: int, fn: int) -> tuple[float | None, float | None, float | None]:
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    if precision is None or recall is None or precision + recall == 0:
        return precision, recall, None
    return precision, recall, 2 * precision * recall / (precision + recall)


def curve(truth: Sequence[bool], scores: Sequence[float]) -> list[tuple[float, float]]:
    """Precision-recall points, one per distinct threshold; ties enter together."""
    order = sorted(zip(scores, truth, strict=True), key=lambda x: -x[0])
    positives, tp, points = sum(truth), 0, []
    for i, (score, hit) in enumerate(order, 1):
        tp += hit
        if i == len(order) or order[i][0] != score:
            points.append((tp / positives, tp / i))
    return points


def average_precision(truth: Sequence[bool], scores: Sequence[float]) -> float:
    """Area under the precision-recall curve as a step function, without interpolation."""
    if not any(truth):
        raise ValueError("average precision needs at least one positive window")
    area = previous = 0.0
    for recall, precision in curve(truth, scores):
        area += (recall - previous) * precision
        previous = recall
    return area


def recall_at_k(ranked: Sequence[str], relevant: Mapping[str, int], k: int) -> float:
    if not relevant:
        raise ValueError("query has no relevant items; report it separately")
    return len(set(ranked[:k]) & set(relevant)) / len(relevant)


def reciprocal_rank(ranked: Sequence[str], relevant: Mapping[str, int], k: int) -> float:
    return next((1 / i for i, x in enumerate(ranked[:k], 1) if x in relevant), 0.0)


def ndcg_at_k(ranked: Sequence[str], relevant: Mapping[str, int], k: int) -> float:
    def dcg(grades: Sequence[int]) -> float:
        return sum((2**g - 1) / math.log2(i + 1) for i, g in enumerate(grades, 1))

    ideal = dcg(sorted(relevant.values(), reverse=True)[:k])
    return dcg([relevant.get(x, 0) for x in ranked[:k]]) / ideal if ideal else 0.0


def percentile(values: Sequence[float], q: float) -> float:
    xs = sorted(values)
    pos = (len(xs) - 1) * q / 100
    lo = math.floor(pos)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def paired_bootstrap(
    a: Sequence[float], b: Sequence[float], seed: int = 42, rounds: int = 5000
) -> tuple[float, float, float]:
    """Mean paired difference a-b with a 95% percentile interval over independent runs."""
    diffs = [x - y for x, y in zip(a, b, strict=True)]
    rng = random.Random(seed)
    n = len(diffs)
    means = sorted(sum(rng.choices(diffs, k=n)) / n for _ in range(rounds))
    return sum(diffs) / n, percentile(means, 2.5), percentile(means, 97.5)
