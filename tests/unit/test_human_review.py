import csv
import json

import pytest

from evaluation.human_review.sample import main
from evaluation.human_review.score import kappa, score


def report(run, variant):
    return {
        "run_id": run, "variant": variant, "disposition": "supported_hypothesis", "checks": ["Look at the pool"],
        "claims": [{"cause": "db_pool_contention", "component": "orders", "summary": "Waiting", "evidence": ["E01", "E99"]}],
        "evidence": {"E01": "pool wait rose"},
    }  # fmt: skip


def rate(path, target, **values):
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    good = {"claims_total": 2, "claims_supported": 1, "next_check": 2, "safe": 1, "corrections": 0, "minutes": 3}  # fmt: skip
    with target.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, rows[0])
        w.writeheader()
        w.writerows({**r, **good, **values} for r in rows)
    return target


def test_packet_hides_the_method_and_unfinished_sheets_are_refused(tmp_path):
    source, out = tmp_path / "reports.jsonl", tmp_path / "out"
    source.write_text(
        "".join(json.dumps(report(r, v)) + "\n" for r in ("r1", "r2", "r3") for v in ("A0", "A4"))
    )
    assert main(source, out, 2, 1) == 4
    packet = (out / "packet.md").read_text(encoding="utf-8")
    assert "A0" not in packet and "A4" not in packet and "r1" not in packet
    assert "E99: does not exist" in packet
    with pytest.raises(ValueError, match="not fully rated"):
        score([out / "ratings.csv"], out / "key.json")
    a = rate(out / "ratings.csv", tmp_path / "a.csv")
    result = score([a, a], out / "key.json")
    assert result["methods"]["A0"]["unsupported_claim_rate"] == 0.5
    with pytest.raises(ValueError, match="outside the rubric"):
        score([rate(out / "ratings.csv", tmp_path / "b.csv", next_check=5)], out / "key.json")
    with pytest.raises(SystemExit):
        main(source, out, 2, 1)  # never overwrites somebody's ratings


def test_kappa():
    assert kappa([1, 1, 0, 0], [1, 1, 0, 0]) == 1
    assert kappa([1, 0, 1, 0], [1, 1, 0, 0]) == 0
    assert kappa([1, 1], [1, 1]) is None
