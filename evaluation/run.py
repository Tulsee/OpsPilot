"""Offline benchmark. Ground truth is read only by the scoring half of this module.

A0 fixed playbook with rules, no model.          A3 model + fixed playbook observations + guidance.
A1 model + initial observations, no guidance.    A4 adaptive tools + guidance, model output ungated.
A2 A1 + guidance.                                A5 the A4 trajectory after the evidence gate.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import platform
import shutil
import statistics
import subprocess
import time
from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import timedelta
from importlib import metadata
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import psutil
import yaml
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import select

from evaluation.metrics import paired_bootstrap, percentile, wilson
from evaluation.splits import load_split, validate_split
from opspilot.agent.steps import InvestigationSteps
from opspilot.investigation import create_investigation
from opspilot.knowledge.embed import SentenceTransformerEmbedder
from opspilot.runtime import Runtime
from opspilot.settings import Settings
from opspilot.storage import models as m
from opspilot.storage.db import session_scope
from opspilot.timeutil import from_us
from opspilot.verification.facts import _NUMBER, describe, unverified_numbers
from opspilot.verification.policy import assess

VARIANTS = ("A0", "A1", "A2", "A3", "A4", "A5")
ALERT_VISIBLE = 135  # two persistent 60 s windows plus 15 s allowed lateness
HEALTHY_OFFSET, HEALTHY_LENGTH = 360, 255


LOW_MEMORY = 6_000_000_000


class LlmSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str
    context_tokens: int
    timeout_seconds: float
    max_calls: int


class Budgets(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_tools: int
    max_rounds: int
    deadline_seconds: float


class Experiment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    experiment_id: str
    seed: int
    cutoff_policy: str
    llm: LlmSpec
    budgets: Budgets
    variants: list[str]

    @field_validator("variants")
    @classmethod
    def _known(cls, v: list[str]) -> list[str]:
        if unknown := set(v) - set(VARIANTS):
            raise ValueError(f"unknown variants {sorted(unknown)}")
        return v


def load_experiment(path: str | Path) -> Experiment:
    e = Experiment.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
    if e.cutoff_policy != "first_alert_plus_120_seconds":
        raise ValueError("unsupported cutoff policy")
    return e


# -- prediction (never sees truth) -------------------------------------------


def raw_disposition(causes: Sequence[str]) -> str:
    """Prespecified reading of ungated output: any named cause is a claimed diagnosis."""
    return (
        "supported_hypothesis"
        if causes and causes[0] != "other_unknown"
        else "insufficient_evidence"
    )


class Bench:
    """One prepared database per run; each variant is a separate investigation inside it."""

    def __init__(self, exp: Experiment, data_root: Path, work: Path) -> None:
        self.exp, self.data_root, self.work = exp, data_root, work
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        base = Settings()
        cache = base.index_dir / "embeddings"
        self.embedder = SentenceTransformerEmbedder(
            base.embedding_model, base.embedding_device, cache
        )
        rt = self._runtime("template")
        self.index_version = rt.index.build("knowledge")
        with rt.engine.connect() as c:
            c.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
        rt.close()

    def _runtime(self, name: str) -> Runtime:
        e = self.exp
        st = Settings(
            database_url=f"sqlite:///{(self.work / f'{name}.db').as_posix()}",
            checkpoint_db=self.work / "unused.db", index_dir=self.work / "index",
            data_root=self.data_root, llm_enabled=True, ollama_model=e.llm.model,
            llm_context_tokens=e.llm.context_tokens, llm_timeout_seconds=e.llm.timeout_seconds,
            max_llm_calls=e.llm.max_calls, max_tool_calls=e.budgets.max_tools,
            max_agent_rounds=e.budgets.max_rounds,
            investigation_timeout_seconds=e.budgets.deadline_seconds,
        )  # fmt: skip
        return Runtime(st, embedder=self.embedder)

    @contextmanager
    def opened(self, run_id: str) -> Iterator[tuple[Runtime, m.Incident, bool]]:
        """A fresh database with this run ingested and detected."""
        shutil.copy(self.work / "template.db", self.work / f"{run_id}.db")
        rt = self._runtime(run_id)
        try:
            rt.ingest(self.data_root / "manifests" / f"{run_id}.json")
            rt.replay(run_id)
            yield rt, *self._incident(rt, run_id)
        finally:
            rt.close()
            for f in self.work.glob(f"{run_id}.db*"):
                f.unlink()

    def predict(self, run_id: str, variants: Sequence[str]) -> list[dict[str, Any]]:
        with self.opened(run_id) as (rt, incident, detected):
            out = []
            for v in variants:
                if v == "A5" and "A4" in variants:
                    continue  # produced together with A4 from one trajectory
                out += self._variant(rt, incident, detected, run_id, v, variants)
            return out

    def investigate(self, rt: Runtime, inc: m.Incident, detected: bool, mode: str) -> str:
        """Create an investigation at the common, label-independent cutoff."""
        seconds = ALERT_VISIBLE + 120 if detected else HEALTHY_LENGTH
        as_of = from_us(inc.start_us) + timedelta(seconds=seconds)
        return create_investigation(
            rt.engine, rt.catalog, inc.incident_id, as_of, mode, rt.agent_config, "benchmark"
        )

    def _incident(self, rt: Runtime, run_id: str) -> tuple[m.Incident, bool]:
        with session_scope(rt.engine) as s:
            inc = s.scalars(select(m.Incident).order_by(m.Incident.start_us)).first()
        if inc is not None:
            return inc, True
        # No alert: use one fixed interval, the same for every run and variant.
        bounds = rt.repo.run_bounds(run_id)
        assert bounds is not None  # noqa: S101
        start = bounds[0] + timedelta(seconds=HEALTHY_OFFSET)
        iid = rt.incidents.create_manual(
            rt.catalog.environment, run_id, ["orders"], start,
            start + timedelta(seconds=HEALTHY_LENGTH), "manual scope", "benchmark",
        )  # fmt: skip
        return rt.incidents.get(iid), False

    def _variant(
        self, rt: Runtime, inc: m.Incident, detected: bool, run_id: str, variant: str,
        wanted: Sequence[str],
    ) -> list[dict[str, Any]]:  # fmt: skip
        inv = self.investigate(rt, inc, detected, "playbook" if variant == "A0" else "agentic")
        steps = rt.steps
        started = time.perf_counter()
        base = {"run_id": run_id, "variant": variant, "detected": detected}
        if variant in ("A0", "A4", "A5"):
            state = steps.run_inline(inv)
        else:
            state = fixed_run(steps, inv, guidance=variant != "A1", follow_up=variant == "A3")
        elapsed = round(time.perf_counter() - started, 3)
        rows = []
        gated = variant in ("A0", "A5")
        rows.append({**base, **self._record(rt, inv, state, gated), "seconds": elapsed})
        if variant == "A4" and "A5" in wanted:
            rows.append({**base, **self._record(rt, inv, state, True), "variant": "A5", "seconds": elapsed})  # fmt: skip
        return rows

    def _record(self, rt: Runtime, inv: str, state: Any, gated: bool) -> dict[str, Any]:
        scope, evidence = rt.steps._scope(state), rt.steps._evidence(state)
        ledger = {e.evidence_id: e for e in evidence}
        verdicts = assess(rt.policy, [e for e in evidence if e.kind != "document"], scope.services)
        if gated:
            found = state["verification"]["findings"]
            claims = [f for f in found if f["verdict"] in ("supported", "conflicting", "plausible")]
            causes, disposition = [f["cause_id"] for f in claims], state["disposition"]
        else:
            claims = state["hypotheses"]
            causes = [h["cause_id"] for h in claims]
            disposition = raw_disposition(causes)
        cites = [(c["cause_id"], i) for c in claims for i in c["supporting_evidence_ids"]]
        supporting = [i for c, i in cites if (a := verdicts.get(c)) and i in a.support]
        numbers = wrong = 0
        for c in claims:
            text = c["reasoning_summary"]
            for i in ledger:
                text = text.replace(i, "")
            numbers += len(_NUMBER.findall(text))
            wrong += len(unverified_numbers(text, list(ledger.values())))
        with session_scope(rt.engine) as s:
            row = s.get_one(m.Investigation, inv)
            tools = s.scalars(select(m.ToolCall).where(m.ToolCall.investigation_id == inv)).all()
        fallback = row.mode == "agentic" and state["hypothesis_origin"] == "playbook"
        return {
            "causes": causes, "disposition": disposition,
            "added_by_verifier": [c["cause_id"] for c in claims if c.get("origin") == "verifier"],
            "citations": len(cites), "citations_valid": sum(i in ledger for _, i in cites),
            "citations_supporting": len(supporting), "numbers": numbers, "numbers_wrong": wrong,
            "tool_calls": len(tools), "tools": [f"{t.tool}:{t.status}" for t in tools],
            "trace": [
                {"seq": t.seq, "tool": t.tool, "arguments": t.arguments, "status": t.status, "error": t.error,
                 "elapsed_ms": t.elapsed_ms, "evidence_ids": t.evidence_ids}
                for t in sorted(tools, key=lambda t: t.seq)
            ],
            "report": {
                "claims": [
                    {"cause": c["cause_id"], "component": c["affected_component"], "summary": c["reasoning_summary"],
                     "evidence": c["supporting_evidence_ids"]} for c in claims
                ],
                "checks": sorted({rt.policy.next_checks[i] for c in claims for i in c.get("next_check_ids", []) if i in rt.policy.next_checks}),
                "evidence": {e.evidence_id: describe(e) for e in evidence},
            },
            "model_calls": row.llm_calls_used, "completed": True, "fallback": fallback,
            "warnings": state["warnings"],
        }  # fmt: skip


def fixed_run(steps: InvestigationSteps, inv: str, guidance: bool, follow_up: bool) -> Any:
    """Model hypotheses over a predetermined set of observations."""
    state: Any = {"investigation_id": inv}
    state.update(steps.start(state))
    state.update(steps.collect(state))
    if guidance:
        state.update(steps.retrieve(state))
    for round_ in range(steps.max_rounds if follow_up else 0):
        state["pending_tool_calls"] = steps.playbook_calls(steps._scope(state), round_)
        state.update(steps.execute(state))
    state.update(steps.hypothesize(state))
    state.update(steps.verify(state))
    return state


# -- scoring -----------------------------------------------------------------


def score(p: dict[str, Any], truth: dict[str, Any]) -> dict[str, Any]:
    expected, causes = truth["expected_dispositions"], truth["causes"]
    healthy = causes == ["normal"]
    answerable = "supported_hypothesis" in expected and not healthy
    single = answerable and len(causes) == 1
    answered = p["disposition"] in ("supported_hypothesis", "multiple_plausible_causes")
    top = p["causes"] if answered else []
    hard = not healthy and not answerable
    return {
        **p, "scenario": truth["scenario_id"],
        "top1": int(top[:1] == causes) if single else None,
        "top3": int(causes[0] in p["causes"][:3]) if single else None,
        "set_recall": len(set(causes) & set(p["causes"][:3])) / len(causes) if answerable and not single else None,
        "answered": int(answered) if answerable else None,
        "abstained_correctly": int(p["disposition"] in expected) if hard else None,
        "false_confident": int(p["disposition"] == "supported_hypothesis") if hard or healthy else None,
        "healthy_correct": int(p["disposition"] in expected) if healthy else None,
    }  # fmt: skip


def _ratio(k: float, n: int) -> dict[str, Any]:
    ci = wilson(int(k), n)
    return {"k": k, "n": n, "value": round(k / n, 4) if n else None,
            "ci95": [round(x, 3) for x in ci] if ci else None}  # fmt: skip


def summarise(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    def rate(key: str) -> dict[str, Any]:
        xs = [r[key] for r in rows if r[key] is not None]
        return _ratio(sum(xs), len(xs))

    def pooled(k: str, n: str) -> dict[str, Any]:
        return _ratio(sum(r[k] for r in rows), sum(r[n] for r in rows))

    chosen = [r for r in rows if r["top1"] is not None and r["answered"]]
    recall = [r["set_recall"] for r in rows if r["set_recall"] is not None]
    secs = [r["seconds"] for r in rows]
    wrong = _ratio(sum(r["numbers_wrong"] for r in rows), sum(r["numbers"] for r in rows))
    return {
        "top1": rate("top1"), "top3": rate("top3"), "coverage": rate("answered"),
        "selective_accuracy": _ratio(sum(r["top1"] for r in chosen), len(chosen)),
        "multi_cause_set_recall": round(sum(recall) / len(recall), 3) if recall else None,
        "abstention_recall": rate("abstained_correctly"), "false_confident": rate("false_confident"),
        "healthy_correct": rate("healthy_correct"),
        "citation_validity": pooled("citations_valid", "citations"),
        "citation_support": pooled("citations_supporting", "citations"),
        "wrong_numbers": wrong, "fallback_rate": _ratio(sum(r["fallback"] for r in rows), len(rows)),
        "first_cause_from_rules": _ratio(
            sum(r["causes"][0] in r["added_by_verifier"] for r in rows if r["causes"]),
            sum(bool(r["causes"]) for r in rows),
        ),
        "completion": _ratio(sum(r["completed"] for r in rows), len(rows)),
        "tool_calls_valid": _ratio(
            sum(t.endswith(":ok") for r in rows for t in r["tools"]), sum(len(r["tools"]) for r in rows)
        ),
        "tool_calls_mean": round(sum(r["tool_calls"] for r in rows) / len(rows), 2),
        "model_calls_mean": round(sum(r["model_calls"] for r in rows) / len(rows), 2),
        "seconds_p50": round(percentile(secs, 50), 2), "seconds_p95": round(percentile(secs, 95), 2),
    }  # fmt: skip


def compare(scored: Sequence[dict[str, Any]], a: str, b: str, key: str, seed: int) -> dict[str, Any] | None:  # fmt: skip
    """Paired difference on identical runs; the run is the independent unit."""
    values: dict[str, dict[str, float]] = defaultdict(dict)
    for r in scored:
        if r[key] is not None:
            values[r["run_id"]][r["variant"]] = r[key]
    pairs = [(v[a], v[b]) for _, v in sorted(values.items()) if a in v and b in v]
    if not pairs:
        return None
    mean, lo, hi = paired_bootstrap([x for x, _ in pairs], [y for _, y in pairs], seed)
    return {"a": a, "b": b, "metric": key, "n": len(pairs), "difference": round(mean, 3), "ci95": [round(lo, 3), round(hi, 3)]}  # fmt: skip


# -- driver ------------------------------------------------------------------


def hardware() -> dict[str, Any]:
    return {
        "platform": platform.platform(), "processor": platform.processor(),
        "cores": psutil.cpu_count(logical=False), "threads": psutil.cpu_count(),
        "ram_gb": round(psutil.virtual_memory().total / 1e9, 1), "gpu": "none used by this project",
    }  # fmt: skip


def model_info(model: str) -> dict[str, Any] | None:
    """Digest and quantisation as the local model server reports them. None when it is not running."""
    try:
        base = "http://127.0.0.1:11434/api"
        tags = httpx.get(f"{base}/tags", timeout=5).json()["models"]
        version = httpx.get(f"{base}/version", timeout=5).json()["version"]
    except (httpx.HTTPError, KeyError, ValueError):
        return None
    found = next((x for x in tags if x["name"] == model), None)
    if found is None:
        return None
    quantization = found.get("details", {}).get("quantization_level")
    return {"digest": found["digest"], "quantization": quantization, "ollama": version}


def packages() -> dict[str, str]:
    names = (
        "langgraph",
        "qdrant-client",
        "sentence-transformers",
        "scikit-learn",
        "drain3",
        "torch",
    )
    out = {"python": platform.python_version()}
    for n in names:
        with contextlib.suppress(metadata.PackageNotFoundError):
            out[n] = metadata.version(n)
    return out


def _git(*args: str) -> str:
    command = ["git", *args]
    done = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603
    return done.stdout.strip()


def interleaved(runs: Sequence[str], data_root: Path) -> list[str]:
    """Rotate through scenarios, so an interrupted or limited pass stays balanced."""
    groups: dict[str, list[str]] = defaultdict(list)
    for r in sorted(runs):
        groups[_truth(data_root, r)["scenario_id"]].append(r)
    width = max(len(g) for g in groups.values())
    return [g[i] for i in range(width) for _, g in sorted(groups.items()) if i < len(g)]


def _truth(data_root: Path, run_id: str) -> dict[str, Any]:
    out: dict[str, Any] = json.loads((data_root / "truth" / f"{run_id}.json").read_text(encoding="utf-8"))  # fmt: skip
    return out


def run_experiments(
    config: Path, split_name: str = "dev", limit: int | None = None,
    data_root: Path = Path("data"), report: Callable[[str], None] = print,
) -> int:  # fmt: skip
    """Resumable: finished runs in predictions.jsonl are kept while the configuration is unchanged."""
    exp = load_experiment(config)
    split = load_split(data_root / "manifests" / "split.json")
    validate_split(split, data_root)
    runs = interleaved(split.runs[split_name], data_root)[:limit]
    out = Path("artifacts/experiments") / exp.experiment_id / split_name
    out.mkdir(parents=True, exist_ok=True)
    files = [Path(config), *sorted(Path("configs").glob("*.yaml"))]
    files += sorted(f for f in Path("src/opspilot").rglob("*") if f.suffix in (".py", ".md"))
    digest = hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()
    manifest = out / "manifest.json"
    predictions = out / "predictions.jsonl"
    if (
        manifest.exists()
        and json.loads(manifest.read_text(encoding="utf-8"))["config_sha256"] != digest
    ):
        raise ValueError(f"{out} holds results of another version; move it away first")
    bench = Bench(exp, data_root, Path("var/bench") / split_name)
    manifest.write_text(
        json.dumps(
            {"experiment": exp.model_dump(), "config_sha256": digest, "split": split_name,
             "commit": _git("rev-parse", "HEAD"), "dirty": bool(_git("status", "--porcelain", "-uno")),
             "index_version": bench.index_version, "runs": runs, "hardware": hardware(),
             "model": model_info(exp.llm.model), "packages": packages()}, indent=1),
        encoding="utf-8",
    )  # fmt: skip
    done: dict[str, set[str]] = defaultdict(set)
    if predictions.exists():
        for line in predictions.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            done[r["run_id"]].add(r["variant"])
    for n, run_id in enumerate(runs, 1):
        todo = [v for v in exp.variants if v not in done[run_id]]
        if not todo:
            continue
        rows = bench.predict(run_id, todo)
        reports: list[dict[str, Any]] = []
        with (out / "tool_traces.jsonl").open("a", encoding="utf-8", newline="\n") as f:
            for r in rows:
                calls = r.pop("trace")
                reports.append(
                    {
                        "run_id": run_id,
                        "variant": r["variant"],
                        "disposition": r["disposition"],
                        **r.pop("report"),
                    }
                )
                f.writelines(
                    json.dumps({"run_id": run_id, "variant": r["variant"], **c}) + "\n"
                    for c in calls
                )
        with (out / "reports.jsonl").open("a", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(r) + "\n" for r in reports)
        with predictions.open("a", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)
        if psutil.virtual_memory().available < LOW_MEMORY:  # the model server caches prompts in RAM
            with contextlib.suppress(httpx.HTTPError):
                httpx.post("http://127.0.0.1:11434/api/generate", json={"model": exp.llm.model, "keep_alive": 0}, timeout=30)  # fmt: skip
        report(
            f"{n}/{len(runs)} {run_id} " + " ".join(f"{r['variant']}={r['seconds']}s" for r in rows)
        )
    score_file(out, data_root, exp)
    return 0


def _share(text: str) -> float:
    k, n = text.split("/")
    return float(k) / float(n)


def tool_requests(path: Path) -> dict[str, dict[str, int]]:
    """Requests per method: how many returned an observation, and how many repeated an earlier one."""
    seen: set[str] = set()
    out: dict[str, dict[str, int]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        t = json.loads(line)
        row = out.setdefault(t["variant"], {"requests": 0, "ok": 0, "repeated": 0})
        same = json.dumps([t["run_id"], t["variant"], t["tool"], t["arguments"]], sort_keys=True)
        row["requests"] += 1
        row["ok"] += t["status"] == "ok"
        row["repeated"] += same in seen
        seen.add(same)
    return out


def score_file(out: Path, data_root: Path, exp: Experiment) -> dict[str, Any]:
    lines = (out / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(x) for x in lines]
    scored = [score(r, _truth(data_root, r["run_id"])) for r in rows]
    by_variant = {v: [r for r in scored if r["variant"] == v] for v in exp.variants}
    metrics: dict[str, Any] = {
        "runs": len({r["run_id"] for r in scored}),
        "missed_by_detector": sorted({r["scenario"] for r in scored if not r["detected"] and r["healthy_correct"] is None}),
        "variants": {v: summarise(rs) for v, rs in by_variant.items() if rs},
        "comparisons": [
            c for a, b in (("A5", "A0"), ("A5", "A4"), ("A2", "A1"), ("A3", "A2"), ("A4", "A3"))
            for key in ("top1", "top3", "false_confident") if (c := compare(scored, a, b, key, exp.seed))
        ],
    }  # fmt: skip
    table: dict[str, dict[str, str]] = defaultdict(dict)
    for v, rs in by_variant.items():
        for sc in sorted({r["scenario"] for r in rs}):
            xs = [r for r in rs if r["scenario"] == sc]
            keys = ("top1", "abstained_correctly", "healthy_correct", "set_recall")
            hits = [next(r[k] for k in keys if r[k] is not None) for r in xs]
            table[sc][v] = f"{sum(hits):g}/{len(hits)}"
    metrics["per_scenario"] = {k: table[k] for k in sorted(table)}
    metrics["macro"] = {
        v: round(statistics.mean(_share(table[sc][v]) for sc in table if v in table[sc]), 4)
        for v in metrics["variants"]
    }
    if (out / "tool_traces.jsonl").exists():
        metrics["tool_requests"] = tool_requests(out / "tool_traces.jsonl")
    metrics["errors"] = [
        {"run_id": r["run_id"], "variant": r["variant"], "scenario": r["scenario"], "causes": r["causes"], "disposition": r["disposition"]}
        for r in scored if 0 in (r["top1"], r["abstained_correctly"], r["healthy_correct"])
    ]  # fmt: skip
    (out / "metrics.json").write_text(json.dumps(metrics, indent=1), encoding="utf-8")
    flat = [
        {"variant": v, **{k: x["value"] if isinstance(x, dict) else x for k, x in m_.items()}}
        for v, m_ in metrics["variants"].items()
    ]
    pd.DataFrame(flat).to_csv(out / "metrics.csv", index=False)
    pd.DataFrame(metrics["per_scenario"]).T.to_csv(out / "per_scenario.csv", index_label="scenario")
    with (out / "errors.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(e) + "\n" for e in metrics["errors"])
    return metrics
