"""Compares local models on 20 fixed development prompts: 10 planning and 10 diagnosis requests.

The prompts are captured once from the real pipeline, so every model sees identical text. Development
runs only: nothing here reads the test split. Finished replies are kept, so the script can resume.
"""

from __future__ import annotations

import argparse
import json
import threading
from pathlib import Path
from typing import Any

import httpx
import psutil
from pydantic import ValidationError

from evaluation.metrics import percentile, wilson
from evaluation.profile import MB, _rss
from evaluation.run import Bench, _truth, hardware, interleaved, load_experiment
from evaluation.splits import load_split
from opspilot.agent.llm import Limits, ModelError, OllamaProvider
from opspilot.agent.model import HypothesisOutput, PlanOutput
from opspilot.verification.policy import assess

MODELS = ("qwen3.5:0.8b", "qwen3:1.7b", "qwen3:4b-instruct", "qwen3.5:4b")
OLLAMA = "http://127.0.0.1:11434"
NEEDS_METRIC = ("get_metric_summary", "get_metric_series")
MIN_FREE_MB = 500


class Capture:
    """Stands in for the model and records what it would have been asked."""

    name = "capture"
    last_usage: dict[str, int] = {}

    def __init__(self) -> None:
        self.seen: list[dict[str, Any]] = []

    def generate(self, messages: list[dict[str, str]], schema: dict[str, Any], limits: Limits) -> str:  # fmt: skip
        self.seen.append({"messages": messages, "schema": schema, "output_tokens": limits.output_tokens})  # fmt: skip
        return '{"calls": [], "hypotheses": []}'


def capture_prompts(target: Path, data_root: Path) -> list[dict[str, Any]]:
    if target.exists():
        return [json.loads(x) for x in target.read_text(encoding="utf-8").splitlines()]
    exp = load_experiment(Path("evaluation/experiments.yaml"))
    runs = interleaved(load_split(data_root / "manifests" / "split.json").runs["dev"], data_root)
    bench = Bench(exp, data_root, Path("var/bench/models"))
    prompts = []
    for run_id in [r for r in runs if _truth(data_root, r)["causes"] != ["normal"]][:10]:
        with bench.opened(run_id) as (rt, inc, detected):
            agent, steps, provider = rt.steps.model, rt.steps, Capture()
            assert agent is not None  # noqa: S101
            agent.provider = provider  # type: ignore[attr-defined]
            state: Any = {"investigation_id": bench.investigate(rt, inc, detected, "agentic")}
            for step in (steps.start, steps.collect, steps.retrieve):
                state.update(step(state))
            scope = steps._scope(state)
            agent.plan(scope, steps._evidence(state), 0, [])
            for round_ in range(steps.max_rounds):
                state["pending_tool_calls"] = steps.playbook_calls(scope, round_)
                state.update(steps.execute(state))
            evidence = steps._evidence(state)
            agent.hypothesize(scope, evidence, [])
            verdicts = assess(rt.policy, [e for e in evidence if e.kind != "document"], scope.services)  # fmt: skip
            truth = _truth(data_root, run_id)
            for kind, seen in zip(("plan", "diagnose"), provider.seen, strict=True):
                prompts.append(
                    {"id": f"{run_id}-{kind}", "kind": kind, **seen, "services": scope.services,
                     "evidence_ids": [e.evidence_id for e in evidence],
                     "support": {k: list(v.support) for k, v in verdicts.items()},
                     "causes": truth["causes"], "single": len(truth["causes"]) == 1 and "supported_hypothesis" in truth["expected_dispositions"]}
                )  # fmt: skip
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("".join(json.dumps(p) + "\n" for p in prompts), encoding="utf-8")
    return prompts


def judge(p: dict[str, Any], raw: str) -> dict[str, Any]:
    """Scores one reply. Unparseable output counts as wrong everywhere it applies."""
    if p["kind"] == "plan":
        try:
            calls = PlanOutput.model_validate_json(raw).calls
        except ValidationError:
            return {"parsed": 0}
        good = [c for c in calls if c.service in p["services"] and (c.metric or c.tool not in NEEDS_METRIC)]  # fmt: skip
        return {"parsed": 1, "calls": len(calls), "calls_valid": len(good)}
    try:
        found = HypothesisOutput.model_validate_json(raw).hypotheses
    except ValidationError:
        return {"parsed": 0, "first": 0 if p["single"] else None, "top3": 0 if p["single"] else None}  # fmt: skip
    cites = [(h.cause_id, i) for h in found for i in h.supporting_evidence_ids]
    named = [h.cause_id for h in found]
    return {
        "parsed": 1, "cites": len(cites), "cites_exist": sum(i in p["evidence_ids"] for _, i in cites),
        "cites_support": sum(i in p["support"].get(c, []) for c, i in cites),
        "first": int(named[:1] == p["causes"]) if p["single"] else None,
        "top3": int(p["causes"][0] in named[:3]) if p["single"] else None,
    }  # fmt: skip


def ask(provider: OllamaProvider, p: dict[str, Any], timeout: float) -> dict[str, Any]:
    done, low, peak = threading.Event(), [psutil.virtual_memory().available / MB], [0.0]

    def watch() -> None:
        while not done.wait(0.5):
            low[0] = min(low[0], psutil.virtual_memory().available / MB)
            peak[0] = max(peak[0], _rss(lambda x: "llama" in (x.info["name"] or "").lower()))
            if low[0] < MIN_FREE_MB:  # protect the computer: unload the model
                httpx.post(f"{OLLAMA}/api/generate", json={"model": provider.name, "keep_alive": 0}, timeout=30)  # fmt: skip
                return

    threading.Thread(target=watch, daemon=True).start()
    raw, error = "", None
    try:
        raw = provider.generate(p["messages"], p["schema"], Limits(4096, p["output_tokens"], timeout))  # fmt: skip
    except ModelError as exc:
        error = str(exc)
    done.set()
    if low[0] < MIN_FREE_MB:
        error = "out_of_memory"
    return {"id": p["id"], "kind": p["kind"], "error": error, "raw": raw, "seconds": round(provider.last_seconds, 2),
            "free_mb": round(low[0]), "rss_mb": round(peak[0]), **provider.last_usage}  # fmt: skip


def run(models: list[str], out: Path, data_root: Path, timeout: float) -> dict[str, Any]:
    prompts = capture_prompts(out / "prompts.jsonl", data_root)
    installed = {x["name"]: x for x in httpx.get(f"{OLLAMA}/api/tags", timeout=10).json()["models"]}
    result: dict[str, Any] = {"prompts": len(prompts), "hardware": hardware(), "models": {}}
    for model in models:
        log = out / f"{model.replace(':', '_')}.jsonl"
        rows = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []  # fmt: skip
        provider, finished = OllamaProvider(OLLAMA, model), {r["id"] for r in rows}
        stopped = any(r["error"] == "out_of_memory" for r in rows)
        if len(finished) < len(prompts) and not stopped:
            provider.generate([{"role": "user", "content": "Reply with {}"}], {"type": "object"}, Limits(4096, 16, 300))  # load  # fmt: skip
        for p in prompts:
            if p["id"] in finished or stopped:
                continue
            row = ask(provider, p, timeout)
            stopped = row["error"] == "out_of_memory"
            rows.append(row)
            with log.open("a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(row) + "\n")
            print(model, row["id"], row["seconds"], row["error"] or "", f"free={row['free_mb']}MB", flush=True)  # fmt: skip
        httpx.post(f"{OLLAMA}/api/generate", json={"model": model, "keep_alive": 0}, timeout=60)
        result["models"][model] = summarise(prompts, rows, installed.get(model, {}))
    return result


def summarise(prompts: list[dict[str, Any]], rows: list[dict[str, Any]], info: dict[str, Any]) -> dict[str, Any]:  # fmt: skip
    by_id = {p["id"]: p for p in prompts}
    scored = [{**r, **judge(by_id[r["id"]], r["raw"])} for r in rows]

    def ratio(k: str, n: str | None = None) -> dict[str, Any]:
        xs = [r for r in scored if r.get(k) is not None]
        total = sum(r[n] for r in xs) if n else len(xs)
        hit = sum(r[k] for r in xs)
        ci = wilson(hit, total)
        return {"k": hit, "n": total, "ci95": [round(x, 3) for x in ci] if ci else None}

    secs = [r["seconds"] for r in scored if r["error"] is None]
    return {
        "digest": info.get("digest", "")[:12], "size_gb": round(info.get("size", 0) / 1e9, 2),
        "quantization": info.get("details", {}).get("quantization_level"),
        "answered": len(rows), "stopped_for_memory": any(r["error"] == "out_of_memory" for r in rows),
        "timeouts": sum(r["error"] == "model_timeout" for r in rows),
        "parsed": ratio("parsed"), "valid_tool_calls": ratio("calls_valid", "calls"),
        "citations_exist": ratio("cites_exist", "cites"), "citations_support": ratio("cites_support", "cites"),
        "first_cause": ratio("first"), "top_three": ratio("top3"),
        "seconds_p50": round(percentile(secs, 50), 1) if secs else None,
        "seconds_p95": round(percentile(secs, 95), 1) if secs else None,
        "model_peak_mb": max((r["rss_mb"] for r in rows), default=0),
        "lowest_free_mb": min((r["free_mb"] for r in rows), default=None),
    }  # fmt: skip


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", default=list(MODELS))
    ap.add_argument("--work", type=Path, default=Path("artifacts/experiments/model-selection"))
    ap.add_argument("--data-root", type=Path, default=Path("data"))
    ap.add_argument("--timeout", type=float, default=180)
    ap.add_argument("--out", type=Path, default=Path("evaluation/results/model_selection.json"))
    a = ap.parse_args()
    text = json.dumps(run(a.models, a.work, a.data_root, a.timeout), indent=1)
    a.out.write_text(text + "\n", encoding="utf-8")
    print(text)
