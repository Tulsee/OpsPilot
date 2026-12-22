from pathlib import Path

import pytest

from evaluation.external import evaluate_file, grouping_accuracy


def test_grouping_accuracy_needs_exactly_the_same_group():
    truth = ["a", "a", "b", "b", "c"]
    assert grouping_accuracy(truth, ["1", "1", "2", "2", "3"]) == 1
    assert grouping_accuracy(truth, ["1", "1", "2", "4", "3"]) == pytest.approx(3 / 5)  # b is split
    assert grouping_accuracy(truth, ["1", "1", "1", "1", "3"]) == pytest.approx(
        1 / 5
    )  # a and b merged


def test_messages_are_redacted_before_mining(tmp_path: Path):
    lines = ["LineId,Label,Content,EventId,EventTemplate"]
    lines += [f"{i},-,login ok for user{i}@example.com,E1,login ok for <*>" for i in range(20)]
    lines += [f"{i},KERNEL,fatal parity stop {i},E2,fatal parity stop <*>" for i in range(20, 30)]
    p = tmp_path / "x.csv"
    p.write_text("\n".join(lines), encoding="utf-8")
    r = evaluate_file("x", p)
    assert r["messages"] == 30 and r["messages_redacted"] == 20
    assert r["grouping_accuracy"] == 1 and r["true_templates"] == 2
    assert r["novelty"] == {
        "alert_lines": 10,
        "alert_unknown": 10,
        "normal_lines": 10,
        "normal_unknown": 0,
    }
