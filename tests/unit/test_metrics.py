import pytest

from evaluation.detection import AlertSpan, FaultSpan, event_metrics, window_counts
from evaluation.grouping import pair_counts
from evaluation.metrics import (
    average_precision,
    ndcg_at_k,
    paired_bootstrap,
    percentile,
    prf,
    recall_at_k,
    reciprocal_rank,
    wilson,
)


def test_wilson_interval_known_value_and_empty():
    lo, hi = wilson(8, 10)
    assert (round(lo, 3), round(hi, 3)) == (0.490, 0.943)
    assert wilson(0, 0) is None


def test_ranking_metrics():
    rel = {"a": 2, "b": 1}
    assert recall_at_k(["a", "x", "b"], rel, 2) == 0.5
    assert reciprocal_rank(["x", "a"], rel, 10) == 0.5
    assert reciprocal_rank(["x"], rel, 10) == 0
    assert ndcg_at_k(["a", "b"], rel, 10) == 1
    assert ndcg_at_k(["b", "a"], rel, 10) < 1
    with pytest.raises(ValueError):
        recall_at_k(["a"], {}, 5)  # zero-relevance queries are reported separately


def test_prf_undefined_denominators_are_none():
    assert prf(0, 0, 0) == (None, None, None)
    assert prf(3, 1, 1) == (0.75, 0.75, 0.75)


def test_percentile():
    assert percentile([1, 2, 3, 4], 50) == 2.5


def test_paired_bootstrap_is_seeded_and_signed():
    a, b = [1, 1, 1, 0, 1, 1], [0, 0, 1, 0, 0, 1]
    d, lo, hi = paired_bootstrap(a, b, seed=1)
    assert d == pytest.approx(0.5) and lo <= d <= hi
    assert paired_bootstrap(a, b, seed=1) == (d, lo, hi)


def test_one_alert_cannot_claim_two_independent_faults():
    faults = [FaultSpan("r", {"payments"}, 100, 200), FaultSpan("r", {"orders"}, 100, 200)]
    alerts = [AlertSpan("r", "orders", 120, 180, 150)]
    m = event_metrics(faults, alerts, healthy_hours=1.0)
    assert (m["faults"], m["detected"]) == (2, 1)
    assert m["median_delay_s"] == 50


def test_alert_outside_any_fault_is_a_false_alert():
    m = event_metrics([], [AlertSpan("r", "orders", 10, 70, 70)], healthy_hours=2.0)
    assert m["false_alerts_per_healthy_hour"] == 0.5


def test_window_counts():
    truth, pred = [True, True, False, False], [True, False, True, False]
    assert window_counts(truth, pred) == (1, 1, 1)


def test_average_precision_known_value_and_ties():
    truth, scores = [True, False, True, False], [0.9, 0.8, 0.7, 0.1]
    assert average_precision(truth, scores) == pytest.approx(0.5 * 1 + 0.5 * 2 / 3)
    # equal scores cannot be ordered, so the result is the share of positives
    assert average_precision(truth, [1.0] * 4) == pytest.approx(0.5)
    with pytest.raises(ValueError, match="positive"):
        average_precision([False], [1.0])


def test_alert_pairs_count_wrong_merges_and_wrong_splits():
    a, b = frozenset({0}), frozenset({1})
    assert pair_counts([("I1", a), ("I1", a), ("I1", b)]) == (1, 2, 0)
    assert pair_counts([("I1", a), ("I2", a)]) == (0, 0, 1)
    # a false alert belongs with nothing, not even with another false alert
    assert pair_counts([("I1", frozenset()), ("I1", frozenset())]) == (0, 1, 0)
