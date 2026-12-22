"""Session-level train/dev/test splits. Windows of one session never cross splits."""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from pydantic import BaseModel

from opspilot.ingestion.manifest import sha256_file

SPLITS = ("train", "dev", "test")
FAULTY = ["S01", "S02", "S03", "S04", "S05", "S06", "S07", "S09", "S10"]
# sessions per scenario; seeds are drawn from disjoint ranges
PLAN = {
    "train": {"S00": 14, "S08": 4, **dict.fromkeys(FAULTY, 2)},
    "dev": {"S00": 4, "S08": 2, **dict.fromkeys(FAULTY, 2)},
    "test": {"S00": 4, "S08": 4, **dict.fromkeys(FAULTY, 4)},
}
SEED_BASE = {"train": 1000, "dev": 2000, "test": 3000}


class Split(BaseModel):
    version: str = "1"
    runs: dict[str, list[str]]
    manifest_sha256: dict[str, str]


def build_split(data_root: Path) -> Path:
    runs: dict[str, list[str]] = {k: [] for k in SPLITS}
    hashes: dict[str, str] = {}
    for truth_file in sorted((data_root / "truth").glob("*.json")):
        truth = json.loads(truth_file.read_text(encoding="utf-8"))
        if truth["split"] not in SPLITS or not truth["injection_verified"]:
            continue  # predefined exclusion: failed injections never enter an analysis
        runs[truth["split"]].append(truth["run_id"])
        hashes[truth["run_id"]] = sha256_file(data_root / "manifests" / f"{truth['run_id']}.json")
    out = data_root / "manifests" / "split.json"
    split = Split(runs=runs, manifest_sha256=hashes)
    validate_split(split, data_root)
    out.write_text(split.model_dump_json(indent=1) + "\n", encoding="utf-8")
    return out


def load_split(path: Path) -> Split:
    return Split.model_validate_json(path.read_text(encoding="utf-8"))


def validate_split(split: Split, data_root: Path) -> None:
    every = [r for k in SPLITS for r in split.runs[k]]
    if len(every) != len(set(every)):
        raise ValueError("a run appears in more than one split")
    for run in every:
        path = data_root / "manifests" / f"{run}.json"
        if sha256_file(path) != split.manifest_sha256[run]:
            raise ValueError(f"manifest changed after the split was frozen: {run}")


def _generate(job: tuple[str, int, str, str]) -> bool:
    from lab.export import write_session
    from lab.runner import simulate_session

    scenario, seed, split, root = job
    session = simulate_session(scenario, seed, split=split)
    write_session(session, Path(root))
    return bool(session.truth["injection_verified"])


def generate_dataset(data_root: Path, workers: int = 3) -> Path:
    jobs = [
        (sid, SEED_BASE[split] + i, split, str(data_root))
        for split, plan in PLAN.items()
        for sid, n in plan.items()
        for i in range(n)
    ]
    with ProcessPoolExecutor(workers) as pool:
        ok = list(pool.map(_generate, jobs))
    print(f"{sum(ok)}/{len(ok)} sessions verified")
    return build_split(data_root)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Generate the benchmark dataset and freeze its split")
    p.add_argument("--data-root", type=Path, default=Path("data"))
    p.add_argument("--workers", type=int, default=3)
    a = p.parse_args()
    print(generate_dataset(a.data_root, a.workers))
