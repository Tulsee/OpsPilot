"""Synthetic aggregate link telemetry. No customer, address or operator data is involved."""

from __future__ import annotations

import argparse
import json
import random
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

import pandas as pd

from lab.shared.recorder import stamp
from opspilot.ingestion.manifest import write_manifest

LINKS = {"access-east": (0.42, 9.0), "ring-north": (0.50, 5.0), "core-uplink": (0.55, 3.0)}
WARMUP, FAULT, COOLDOWN, STEP = 420, 240, 240, 15


class Scenario(NamedTuple):
    link: str | None
    cause: str | None


SCENARIOS = {
    "healthy": Scenario(None, None),
    "saturation": Scenario("ring-north", "link_saturation"),
    "impairment": Scenario("access-east", "link_impairment"),
    "collector_gap": Scenario("core-uplink", "telemetry_missing"),
}


def _values(link: str, hit: str | None, rng: random.Random) -> tuple[float, float, float]:
    use, delay = LINKS[link]
    use = min(0.85, max(0.05, rng.gauss(use, 0.03)))
    loss, delay = abs(rng.gauss(0.0005, 0.0004)), max(0.5, rng.gauss(delay, 0.5))
    if hit == "link_saturation":
        use, loss, delay = rng.uniform(0.96, 1.0), rng.uniform(0.03, 0.07), delay + rng.uniform(60, 110)  # fmt: skip
    elif hit == "link_impairment":
        loss, delay = rng.uniform(0.04, 0.09), delay + rng.uniform(35, 60)
    return use, loss, delay


def write_link_session(name: str, data_root: Path, seed: int = 1) -> Path:
    sc = SCENARIOS[name]
    rng = random.Random(f"{name}-{seed}")
    run_id = f"isp-{rng.getrandbits(40):010x}"
    start = datetime(2026, 12, 1, tzinfo=UTC).timestamp() + 60 * rng.randrange(20_000)
    rows: list[dict[str, Any]] = []
    for offset in range(0, WARMUP + FAULT + COOLDOWN + 1, STEP):
        active = WARMUP < offset <= WARMUP + FAULT
        for link in LINKS:
            hit = sc.cause if active and link == sc.link else None
            if hit == "telemetry_missing":
                continue
            values = _values(link, hit, rng)
            for metric, unit, value in zip(
                ("link_utilization_ratio", "link_packet_loss_ratio", "link_latency_ms"),
                ("ratio", "ratio", "ms"), values, strict=True,
            ):  # fmt: skip
                rows.append(
                    {
                        "run_id": run_id, "service": link, "environment": "isp-synthetic",
                        "observed_at": stamp(start + offset + 1), "source_kind": "synthetic_isp",
                        "sample_id": f"l-{len(rows):07d}", "event_time": stamp(start + offset),
                        "metric": metric, "statistic": "gauge", "unit": unit, "value": value,
                        "labels": json.dumps({"interface": "aggregate"}), "bucket_le": None,
                    }
                )  # fmt: skip
    folder = data_root / "raw" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_parquet(folder / "metrics.parquet", index=False)
    return write_manifest(
        data_root, run_id, "isp-synthetic", "synthetic_isp", {"metrics": "metrics.parquet"}
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(prog="lab.isp")
    p.add_argument("--scenario", choices=sorted(SCENARIOS), default="saturation")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--out", type=Path, default=Path("data"))
    a = p.parse_args()
    print(write_link_session(a.scenario, a.out, a.seed))
