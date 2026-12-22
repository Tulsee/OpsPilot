"""Command line. Exit codes: 0 success, 1 degraded or failed check, 2 invalid request.

The lab and evaluation packages are imported only by the demo, training and benchmark commands.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

from opspilot.operations import OperationError, StorageLow, apply_retention, backup, delete_run
from opspilot.operations import restore as restore_backup
from opspilot.settings import Settings


def _runtime(st: Settings) -> Any:
    from opspilot.runtime import Runtime

    return Runtime(st)


def _use_checkout() -> None:
    """The lab and evaluation packages live in the repository, not in the installed package."""
    if not Path("lab/runner.py").is_file():
        raise OperationError("run this command from the root of the OpsPilot repository")
    sys.path.insert(0, str(Path.cwd()))


def _emit(value: Any) -> None:
    print(json.dumps(value, indent=2, default=str))


def _doctor(st: Settings, _: argparse.Namespace) -> int:
    from sqlalchemy import text

    from opspilot.agent.llm import OllamaProvider
    from opspilot.operations import require_space

    checks: dict[str, str] = {}

    def check(name: str, fn: Any, required: bool = True) -> None:
        try:
            checks[name] = fn() or "ok"
        except Exception as exc:
            checks[name] = f"{'FAILED' if required else 'degraded'}: {exc}"

    check("disk", lambda: require_space(Path(".")))
    rt: Any = None

    def open_runtime() -> str:
        nonlocal rt
        rt = _runtime(st)
        with rt.engine.connect() as c:
            c.execute(text("SELECT 1"))
        return "ok"

    check("database", open_runtime)
    if rt is not None:
        if rt.index.version:
            checks["knowledge_index"] = "ok"
        else:
            checks["knowledge_index"] = "degraded: run `opspilot index-knowledge`"

        def model() -> str:
            if not st.llm_enabled:
                return "disabled, the fixed playbook is used"
            if not OllamaProvider(st.ollama_base_url, st.ollama_model).available():
                raise RuntimeError(f"start Ollama and run `ollama pull {st.ollama_model}`")
            return f"ok ({st.ollama_model})"

        check("model", model, required=False)
        rt.close()
    for k, v in checks.items():
        print(f"{k:16} {v}")
    return int(any(v.startswith(("FAILED", "degraded")) for v in checks.values()))


def _ingest(st: Settings, a: argparse.Namespace) -> int:
    rt = _runtime(st)
    try:
        r = rt.ingest(a.manifest)
        _emit({"run_id": r.run_id, "status": r.status, "inserted": r.inserted, "skipped": r.skipped, "rejected": r.rejected})  # fmt: skip
    finally:
        rt.close()
    return 0


def _index(st: Settings, a: argparse.Namespace) -> int:
    rt = _runtime(st)
    try:
        _emit(
            {"index_version": rt.index.build(*([a.source] if a.source else st.knowledge_sources))}
        )
    finally:
        rt.close()
    return 0


def _replay(st: Settings, a: argparse.Namespace) -> int:
    rt = _runtime(st)
    try:
        if rt.repo.run_bounds(a.run_id) is None:
            raise OperationError(f"unknown run {a.run_id}; ingest its manifest first")
        rt.replay(a.run_id)
        _emit({"run_id": a.run_id, "incidents": _incidents(rt, a.run_id)})
    finally:
        rt.close()
    return 0


def _incidents(rt: Any, run_id: str) -> list[str]:
    from sqlalchemy import select

    from opspilot.storage import models as m
    from opspilot.storage.db import session_scope

    with session_scope(rt.engine) as s:
        q = select(m.Incident.incident_id).where(m.Incident.run_id == run_id)
        return list(s.scalars(q.order_by(m.Incident.number)))


def _investigate(st: Settings, a: argparse.Namespace) -> int:
    rt = _runtime(st)
    try:
        print(_run_investigation(rt, a.incident_id, a.mode, a.as_of))
    finally:
        rt.close()
    return 0


def _run_investigation(rt: Any, incident_id: str, mode: str, as_of: str | None = None) -> str:
    import uuid

    from sqlalchemy import select

    from opspilot.investigation import default_cutoff
    from opspilot.reports.render import render_markdown
    from opspilot.storage import models as m
    from opspilot.storage.db import session_scope
    from opspilot.timeutil import parse_iso

    with session_scope(rt.engine) as s:
        if s.get(m.Incident, incident_id) is None:
            raise OperationError(f"unknown incident {incident_id}")
    cutoff = parse_iso(as_of) if as_of else default_cutoff(rt.engine, incident_id)
    inv = rt.queue.request_investigation(incident_id, cutoff, mode, "cli", uuid.uuid4().hex)
    while True:
        with session_scope(rt.engine) as s:
            row = s.get_one(m.Investigation, inv.investigation_id)
            report = s.scalar(
                select(m.Report).where(m.Report.investigation_id == row.investigation_id)
            )
        if row.status not in ("QUEUED", "RUNNING"):
            break
        if not rt.worker.run_once():
            raise OperationError("another worker holds this investigation; check the dashboard")
    if report is None:
        raise OperationError(f"investigation ended as {row.status}: {row.error}")
    note = f"Investigation {row.investigation_id} is awaiting review in the dashboard."
    return f"{render_markdown(report.payload)}\n{note}"


def _demo(st: Settings, a: argparse.Namespace) -> int:
    """Record a clear and an ambiguous incident, detect both, then investigate them."""
    _use_checkout()
    from lab.export import write_session
    from lab.runner import simulate_session

    rt = _runtime(st)
    try:
        if rt.index.version is None:
            rt.index.build(*st.knowledge_sources)
        for scenario in a.scenario or ["S03", "S10"]:
            manifest = write_session(simulate_session(scenario, a.seed), st.data_root)
            run_id = rt.ingest(manifest).run_id
            incidents = _incidents(rt, run_id)
            if not incidents:
                rt.replay(run_id)
                incidents = _incidents(rt, run_id)
            print(f"\n=== recording {run_id}: incidents {', '.join(incidents) or 'none'} ===")
            if incidents and not a.no_investigate:
                print(_run_investigation(rt, incidents[0], a.mode))
    finally:
        rt.close()
    print("\nRun `uv run opspilot serve` and open http://127.0.0.1:8000 to review the reports.")
    return 0


def _train(st: Settings, _: argparse.Namespace) -> int:
    _use_checkout()
    from evaluation.detection import train

    _robust, forest = train(st.data_root, st.model_dir)
    _emit({"detector": forest.version, "model_dir": str(st.model_dir)})
    return 0


def _evaluate(st: Settings, a: argparse.Namespace) -> int:
    _use_checkout()
    from evaluation.run import run_experiments

    return run_experiments(a.config, a.split, a.limit, st.data_root)


def _serve(st: Settings, _: argparse.Namespace) -> int:
    import uvicorn

    from opspilot.api.app import create_app

    uvicorn.run(create_app(st), host=st.app_host, port=st.app_port, server_header=False)
    return 0


def _migrate(st: Settings, _: argparse.Namespace) -> int:
    from opspilot.storage.db import migrate

    migrate(st.database_url)
    print("database is up to date")
    return 0


def _backup(st: Settings, a: argparse.Namespace) -> int:
    print(
        backup(st.database_url, st.checkpoint_db, st.knowledge_dir, a.out, st.knowledge_sources[1])
    )
    return 0


def _restore(_: Settings, a: argparse.Namespace) -> int:
    restore_backup(a.backup, a.target)
    print(
        f"restored to {a.target}; point DATABASE_URL and CHECKPOINT_DB there, then run index-knowledge"
    )
    return 0


def _retention(st: Settings, _: argparse.Namespace) -> int:
    rt = _runtime(st)
    try:
        _emit({"expired_runs": apply_retention(rt.engine, st.telemetry_retention_days)})
    finally:
        rt.close()
    return 0


def _delete(st: Settings, a: argparse.Namespace) -> int:
    if a.confirm != a.run_id:
        raise OperationError("repeat the run id with --confirm to delete it and all its reports")
    rt = _runtime(st)
    try:
        _emit(delete_run(rt.engine, st.checkpoint_db, a.run_id))
    finally:
        rt.close()
    return 0


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="opspilot", description="Read-only incident investigation")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name: str, fn: Any, text: str) -> argparse.ArgumentParser:
        c = sub.add_parser(name, help=text)
        c.set_defaults(fn=fn)
        return c

    add("doctor", _doctor, "check storage, index and model")
    add("migrate", _migrate, "apply database migrations")
    add("ingest", _ingest, "ingest a recording").add_argument(
        "--manifest", type=Path, required=True
    )
    add("index-knowledge", _index, "build the runbook index").add_argument("--source", type=Path)
    add("train-detector", _train, "fit the anomaly detector").add_argument(
        "--split", choices=["train"], default="train"
    )
    add("replay", _replay, "run detection over a recording").add_argument("--run-id", required=True)
    c = add("investigate", _investigate, "investigate an incident")
    c.add_argument("--incident-id", required=True)
    c.add_argument("--mode", choices=["agentic", "playbook"], default="agentic")
    c.add_argument("--as-of", help="evidence cutoff, ISO 8601 with offset")
    c = add("demo", _demo, "record and investigate two synthetic incidents")
    c.add_argument("--scenario", action="append", help="lab scenario id, repeatable")
    c.add_argument("--seed", type=int, default=7)
    c.add_argument("--mode", choices=["agentic", "playbook"], default="playbook")
    c.add_argument("--no-investigate", action="store_true")
    c = add("evaluate", _evaluate, "run the offline benchmark")
    c.add_argument("--config", type=Path, default=Path("evaluation/experiments.yaml"))
    c.add_argument("--split", choices=["dev", "test"], default="dev")
    c.add_argument("--limit", type=int, help="use only the first N runs per variant")
    add("serve", _serve, "start the API, worker and dashboard")
    add("backup", _backup, "write a consistent backup").add_argument(
        "--out", type=Path, default=Path("var/backups")
    )
    c = add("restore", _restore, "restore a backup into an empty directory")
    c.add_argument("--backup", type=Path, required=True)
    c.add_argument("--target", type=Path, required=True)
    add("retention", _retention, "expire old raw telemetry")
    c = add("delete-run", _delete, "erase a recording and everything derived from it")
    c.add_argument("--run-id", required=True)
    c.add_argument("--confirm", default="")
    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    args = _parser().parse_args(argv)
    try:
        code: int = args.fn(Settings(), args)
        return code
    except (OperationError, StorageLow, ValueError, FileNotFoundError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
