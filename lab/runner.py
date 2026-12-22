"""Scenario runner. Writes runtime telemetry and private ground truth to separate locations."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import random
import secrets
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from lab.shared.behavior import Fault, FaultController, LabModel
from lab.shared.recorder import Recorder, stamp
from lab.shared.serve import LabCluster
from lab.shared.simulate import VirtualLab
from lab.workload import arrivals, drive

SCENARIO_FILE = Path(__file__).parent / "scenarios" / "scenarios.yaml"
SIM_EPOCH = 1_796_100_000.0  # 2026-12-01, aligned to a minute


@dataclass
class Session:
    run_id: str
    logs: list[dict[str, Any]]
    metrics: list[dict[str, Any]]
    spans: list[dict[str, Any]]
    changes: list[dict[str, Any]]
    truth: dict[str, Any]


@dataclass
class _Plan:
    controller: FaultController
    truth_faults: list[dict[str, Any]] = field(default_factory=list)
    burst: tuple[float, float, float] | None = None
    gap: tuple[float, float, str] | None = None


@lru_cache(maxsize=1)
def _document() -> dict[str, Any]:
    return yaml.safe_load(SCENARIO_FILE.read_text(encoding="utf-8"))


def load_scenarios() -> dict[str, dict[str, Any]]:
    return _document()["scenarios"]


def _plan(spec: dict[str, Any], rng: random.Random, start: float, end: float) -> _Plan:
    faults, truth = [], []
    for f in spec.get("faults", []):
        faults.append(Fault(f["mode"], start, end, rng.uniform(*f["amount"])))
        truth.append(
            {"cause": f["cause"], "service": f["service"], "severity": round(faults[-1].amount, 3)}
        )
    plan = _Plan(FaultController(faults), truth)
    if b := spec.get("burst"):
        plan.burst = (start, end, rng.uniform(*b["rate"]))
        if "cause" in b:
            truth.append(
                {"cause": b["cause"], "service": b["service"], "severity": round(plan.burst[2], 2)}
            )
    if g := spec.get("metric_gap"):
        plan.gap = (start, end, g["service"])
        truth.append({"cause": g["cause"], "service": g["service"], "severity": 1.0})
    for t in truth:
        t |= {"start_utc": stamp(start), "end_utc": stamp(end)}
    return plan


def _hide(rec: Recorder, hide: dict[str, list[str]]) -> None:
    rec.metrics = [m for m in rec.metrics if m["metric"] not in hide.get("metrics", [])]
    rec.spans = [s for s in rec.spans if s["operation"] not in hide.get("operations", [])]
    rec.logs = [x for x in rec.logs if x["event_code"] not in hide.get("event_codes", [])]


def _verified(spec: dict[str, Any], plan: _Plan, rec: Recorder, statuses: int) -> bool:
    if statuses == 0:
        return False
    if any(plan.controller.hits.get(f.mode, 0) == 0 for f in plan.controller.faults):
        return False
    if plan.gap:
        lo, hi = stamp(plan.gap[0]), stamp(plan.gap[1])
        return not any(
            m["service"] == plan.gap[2] and lo < m["event_time"] < hi for m in rec.metrics
        )
    return True


def _session(sid: str, seed: int, rec: Recorder, plan: _Plan, n: int, split: str | None) -> Session:
    spec = load_scenarios()[sid]
    verified = _verified(spec, plan, rec, n)
    _hide(rec, spec.get("hide", {}))
    truth = {
        "run_id": rec.run_id,
        "scenario_id": sid,
        "scenario_version": _document()["version"],
        "seed": seed,
        "causes": spec["causes"],
        "faults": plan.truth_faults,
        "expected_dispositions": spec.get("dispositions", ["supported_hypothesis"]),
        "injection_verified": verified,
        "split": split,
    }
    return Session(rec.run_id, rec.logs, rec.metrics, rec.spans, rec.changes, truth)


def simulate_session(
    sid: str,
    seed: int,
    warmup_s: int = 420,
    fault_s: int = 240,
    cooldown_s: int = 180,
    scrape_s: int = 15,
    trace_rate: float = 0.25,
    split: str | None = None,
) -> Session:
    """Generate one reproducible session in virtual time (no sleeping, no network)."""
    spec = load_scenarios()[sid]
    digest = hashlib.sha256(f"opspilot-lab|{sid}|{seed}".encode()).hexdigest()
    rng = random.Random(int(digest[:16], 16))
    run_id = f"run-{digest[16:26]}"
    t0 = SIM_EPOCH + (int(digest[26:32], 16) % 20_000) * 60
    onset = t0 + warmup_s + rng.uniform(0, 20)
    clear, end = onset + fault_s, t0 + warmup_s + fault_s + cooldown_s
    plan = _plan(spec, rng, onset, clear)
    rec = Recorder(run_id, rng)
    lab = VirtualLab(rec, LabModel(rng, plan.controller), rng, trace_rate)
    if spec.get("release"):
        rec.change("orders", onset - 2, "1.4.0", "Deploy orders 1.4.0: request parsing update")
    elif rng.random() < 0.3:
        # ordinary deploys happen in unrelated sessions too, so a change event alone proves nothing
        svc = rng.choice(["gateway", "orders", "payments"])
        rec.change(svc, t0 + rng.uniform(30, warmup_s), "1.3.7", f"Deploy {svc} 1.3.7: log format")
    pattern = rng.choice(["steady", "periodic"])
    times = list(arrivals(rng, t0, end, rng.uniform(1.6, 2.4), pattern, plan.burst))
    scrapes = []
    for i in range(int((end - t0) // scrape_s) + 1):
        at = t0 + i * scrape_s
        skip = {plan.gap[2]} if plan.gap and plan.gap[0] <= at < plan.gap[1] else set()
        scrapes.append((at, skip))
    lab.run(times, scrapes)
    return _session(sid, seed, rec, plan, len(times), split)


async def live_session(
    sid: str,
    seed: int,
    warmup_s: float = 300,
    fault_s: float = 240,
    cooldown_s: float = 180,
    scrape_s: float = 15,
    rate: float = 2.0,
    ports: dict[str, int] | None = None,
) -> Session:
    """Run the real HTTP services on loopback. Faults expire even if the workload stalls."""
    spec = load_scenarios()[sid]
    rng = random.Random(seed)
    t0 = time.time() + 0.5
    onset, clear = t0 + warmup_s, t0 + warmup_s + fault_s
    end = clear + cooldown_s
    plan = _plan(spec, rng, onset, clear)
    run_id = f"run-{secrets.token_hex(5)}"
    async with LabCluster(seed, plan.controller, run_id, ports) as lab:
        if spec.get("release"):
            lab.recorder.change("orders", onset - 1, "1.4.0", "Deploy orders 1.4.0: parsing update")

        async def scraper() -> None:
            while time.time() < end:
                now = time.time()
                gap = plan.gap
                lab.recorder.scrape(now, {gap[2]} if gap and gap[0] <= now < gap[1] else None)
                await asyncio.sleep(scrape_s)

        times = list(arrivals(rng, t0, end, rate, "steady", plan.burst))
        _, statuses = await asyncio.gather(scraper(), drive(lab.ports["gateway"], times, rng))
        lab.recorder.scrape(time.time())
        return _session(sid, seed, lab.recorder, plan, len(statuses), None)


async def serve_forever(ports: dict[str, int], rate: float) -> None:
    async with LabCluster(1, FaultController([]), ports=ports) as lab:
        print(f"lab running on {lab.ports} (Ctrl+C to stop)")
        rng = random.Random(1)
        while True:
            now = time.time()
            await drive(lab.ports["gateway"], list(arrivals(rng, now, now + 30, rate)), rng)
            for rows in (lab.recorder.logs, lab.recorder.spans, lab.recorder.metrics):
                rows.clear()


def main(argv: list[str] | None = None) -> int:
    from lab.export import write_session

    p = argparse.ArgumentParser(prog="lab.runner")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("simulate", "live"):
        s = sub.add_parser(name)
        s.add_argument("--scenario", choices=sorted(load_scenarios()), default="S00")
        s.add_argument("--seed", type=int, default=42)
        s.add_argument("--out", type=Path, default=Path("data"))
        if name == "live":
            s.add_argument("--warmup", type=float, default=300)
            s.add_argument("--duration", type=float, default=240)
            s.add_argument("--cooldown", type=float, default=120)
    s = sub.add_parser("serve")
    s.add_argument("--rate", type=float, default=2.0)
    a = p.parse_args(argv)
    if a.cmd == "serve":
        try:
            asyncio.run(serve_forever({"gateway": 8101, "orders": 8102, "payments": 8103}, a.rate))
        except KeyboardInterrupt:
            pass
        return 0
    if a.cmd == "simulate":
        session = simulate_session(a.scenario, a.seed)
    else:
        session = asyncio.run(live_session(a.scenario, a.seed, a.warmup, a.duration, a.cooldown))
    manifest = write_session(session, a.out)
    print(f"{session.run_id} verified={session.truth['injection_verified']} manifest={manifest}")
    return 0 if session.truth["injection_verified"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
