"""Cold/warm resource profile of the application, with the local model measured separately."""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import psutil

from evaluation.metrics import percentile
from evaluation.run import hardware

MB = 1024 * 1024


def _rss(match: Callable[[psutil.Process], bool]) -> float:
    total = 0
    for p in psutil.process_iter(["name"]):
        try:
            if match(p):
                total += p.memory_info().rss
        except psutil.Error:
            continue
    return total / MB


class Peak:
    """Samples resident memory twice a second."""

    def __init__(self, server: psutil.Process) -> None:
        self.app = self.ollama = 0.0
        self.free = psutil.virtual_memory().available / MB
        self.server, self._stop = server, threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop.wait(0.5):
            family = {self.server.pid, *(c.pid for c in self.server.children(recursive=True))}
            self.app = max(self.app, _rss(lambda p, f=family: p.pid in f))
            self.ollama = max(self.ollama, _rss(lambda p: "ollama" in (p.info["name"] or "").lower() or "llama" in (p.info["name"] or "").lower()))  # fmt: skip
            self.free = min(self.free, psutil.virtual_memory().available / MB)

    def __enter__(self) -> Peak:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join()


def ingestion_rate(folder: Path) -> dict[str, Any]:
    """Records per second for one simulated session, repeated in fresh databases."""
    from lab.export import write_session
    from lab.runner import simulate_session
    from opspilot.catalog import load_catalog
    from opspilot.ingestion.pipeline import ingest_manifest
    from opspilot.storage.db import create_db_engine, migrate

    catalog, rates, stored = load_catalog("configs/services.yaml"), [], 0
    manifest = write_session(simulate_session("S03", 901), folder / "ingest")
    for i in range(5):
        db = folder / f"ingest-{time.time_ns()}-{i}.db"
        url = f"sqlite:///{db.as_posix()}"
        migrate(url)
        engine = create_db_engine(url)
        t = time.perf_counter()
        stored = ingest_manifest(engine, manifest, folder / "ingest", catalog).inserted
        rates.append(stored / (time.perf_counter() - t))
        engine.dispose()
        for f in folder.glob(f"{db.name}*"):
            f.unlink()
    return {"records": stored, "records_per_second_median": round(percentile(rates, 50)), "repeats": len(rates)}  # fmt: skip


def _latency(c: httpx.Client, path: str, n: int) -> list[float]:
    times = []
    for _ in range(n):
        t = time.perf_counter()
        c.get(path).raise_for_status()
        times.append((time.perf_counter() - t) * 1000)
    return times


def profile(model: str, folder: Path) -> dict[str, Any]:
    """Prepares a demo database in `folder` once, then measures a fresh server process."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {
        **os.environ, "DATABASE_URL": f"sqlite:///{(folder / 'opspilot.db').as_posix()}",
        "CHECKPOINT_DB": str(folder / "checkpoints.db"), "INDEX_DIR": str(folder / "index"),
        "DATA_ROOT": str(folder / "data"),
        "APP_PORT": str(port), "OLLAMA_MODEL": model,
    }  # fmt: skip
    if not (folder / "opspilot.db").exists():
        demo = [sys.executable, "-m", "opspilot.cli", "demo", "--no-investigate"]
        subprocess.run(demo, env=env, check=True, stdout=subprocess.DEVNULL)  # noqa: S603
    ollama = httpx.Client(base_url="http://127.0.0.1:11434", timeout=30)
    ollama.post("/api/generate", json={"model": model, "keep_alive": 0})  # cold model start
    out: dict[str, Any] = {"hardware": hardware(), "model": model}
    started = time.perf_counter()
    server = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "opspilot.cli", "serve"], env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    try:
        c = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30)
        while True:
            try:
                if c.get("/health/live").status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.1)
            if time.perf_counter() - started > 90:
                raise RuntimeError("server did not start")
        out["server_start_s"] = round(time.perf_counter() - started, 2)
        proc = psutil.Process(server.pid)
        out["idle_rss_mb"] = round(_rss(lambda p: p.pid in {proc.pid, *(x.pid for x in proc.children(recursive=True))}))  # fmt: skip
        incident = c.get("/api/v1/incidents").json()["items"][0]["incident_id"]
        for path in ("/api/v1/services", "/api/v1/incidents", f"/api/v1/incidents/{incident}"):
            times = _latency(c, path, 40)
            out.setdefault("api_ms", {})[path.replace(incident, "{id}")] = {
                "p50": round(percentile(times, 50), 1), "p95": round(percentile(times, 95), 1), "n": len(times),
            }  # fmt: skip
        out["investigations"], busy = [], []
        for label, mode in (
            ("playbook, cold", "playbook"), ("playbook, warm", "playbook"),
            ("agentic, cold model", "agentic"), ("agentic, warm model", "agentic"),
        ):  # fmt: skip
            with Peak(proc) as peak:
                t = time.perf_counter()
                r = c.post(
                    f"/api/v1/incidents/{incident}/investigations", json={"mode": mode},
                    headers={"Idempotency-Key": f"profile-{label}-{time.time_ns()}"},
                )  # fmt: skip
                r.raise_for_status()
                inv = r.json()["investigation_id"]
                while (d := c.get(f"/api/v1/investigations/{inv}").json())["status"] in ("QUEUED", "RUNNING"):  # fmt: skip
                    if mode == "agentic" and d["status"] == "RUNNING":
                        busy += _latency(c, "/api/v1/services", 1)
                    time.sleep(0.2)
                wall = time.perf_counter() - t
            out["investigations"].append(
                {"case": label, "status": d["status"], "wall_s": round(wall, 2),
                 "app_peak_rss_mb": round(peak.app), "ollama_peak_rss_mb": round(peak.ollama),
                 "lowest_free_ram_mb": round(peak.free)}
            )  # fmt: skip
        out["api_ms_during_model_run"] = {
            "path": "/api/v1/services", "p50": round(percentile(busy, 50), 1), "p95": round(percentile(busy, 95), 1), "n": len(busy),
        }  # fmt: skip
    finally:
        server.terminate()
        server.wait(20)
    out["ingestion"] = ingestion_rate(folder)
    out["disk_mb"] = {
        "database": round((folder / "opspilot.db").stat().st_size / MB, 1),
        "index": round(sum(f.stat().st_size for f in (folder / "index").rglob("*") if f.is_file()) / MB, 1),
    }  # fmt: skip
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="qwen3.5:0.8b")
    ap.add_argument("--folder", type=Path, default=Path("var/profile"))
    ap.add_argument("--out", type=Path, default=Path("evaluation/results/resources.json"))
    a = ap.parse_args()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(profile(a.model, a.folder), indent=1)
    a.out.write_text(text + "\n", encoding="utf-8")
    print(text)
