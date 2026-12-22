import json

import pytest

from evaluation.splits import build_split, load_split, validate_split
from lab.export import write_session
from lab.runner import simulate_session
from opspilot.ingestion.manifest import ManifestError, load_manifest


@pytest.fixture
def exported(tmp_path):
    s = simulate_session("S03", seed=1, warmup_s=60, fault_s=60, cooldown_s=30)
    return s, write_session(s, tmp_path), tmp_path


def test_truth_is_written_outside_the_runtime_tree(exported):
    s, manifest, root = exported
    run_dir = root / "raw" / s.run_id
    assert {p.name for p in run_dir.iterdir()} == {
        "logs.jsonl",
        "metrics.parquet",
        "spans.jsonl",
        "changes.jsonl",
    }
    assert "db_pool_contention" in (root / "truth" / f"{s.run_id}.json").read_text()
    text = manifest.read_text()
    assert "S03" not in text and "db_pool" not in text and "seed" not in text


def test_manifest_verifies_real_digests(exported):
    s, manifest, root = exported
    m = load_manifest(manifest, root)
    assert m.run_id == s.run_id and len(m.files) == 4
    target = root / "raw" / s.run_id / "logs.jsonl"
    target.write_text(target.read_text() + "\n")
    with pytest.raises(ManifestError, match="sha256"):
        load_manifest(manifest, root)


@pytest.mark.parametrize("path", ["../../truth/x.json", "/etc/passwd", "C:/x.jsonl", "a.zip"])
def test_manifest_rejects_unsafe_paths(exported, path):
    _, manifest, root = exported
    doc = json.loads(manifest.read_text())
    doc["files"][0]["path"] = path
    manifest.write_text(json.dumps(doc))
    with pytest.raises(ManifestError):
        load_manifest(manifest, root)


def test_manifest_rejects_wrong_schema_version(exported):
    _, manifest, root = exported
    doc = json.loads(manifest.read_text()) | {"schema_version": "9"}
    manifest.write_text(json.dumps(doc))
    with pytest.raises(ManifestError):
        load_manifest(manifest, root)


def test_split_is_by_session_disjoint_and_tamper_evident(tmp_path):
    for i, split in enumerate(["train", "dev", "test"]):
        s = simulate_session("S00", seed=i, warmup_s=60, fault_s=60, cooldown_s=0, split=split)
        write_session(s, tmp_path)
    path = build_split(tmp_path)
    split = load_split(path)
    assert [len(split.runs[k]) for k in ("train", "dev", "test")] == [1, 1, 1]
    validate_split(split, tmp_path)
    assert "S00" not in path.read_text()
    split.runs["test"].append(split.runs["train"][0])
    with pytest.raises(ValueError, match="more than one split"):
        validate_split(split, tmp_path)
