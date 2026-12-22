"""Backup, restore, retention, deletion and disk guard."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Engine, delete, func, select
from sqlalchemy.engine import make_url

from opspilot.ingestion.pipeline import delete_run_telemetry
from opspilot.storage import models as m
from opspilot.storage.db import audit, now_us, session_scope

MIN_FREE_BYTES = 500 * 1024 * 1024
DAY_US = 86_400_000_000
BUSY = ("QUEUED", "RUNNING", "AWAITING_REVIEW")


class OperationError(RuntimeError):
    pass


class StorageLow(RuntimeError):
    pass


def require_space(path: Path) -> None:
    """Refuse new work before the disk fills; existing reports stay readable."""
    probe = path.resolve()
    while not probe.exists():
        probe = probe.parent
    if shutil.disk_usage(probe).free < MIN_FREE_BYTES:
        raise StorageLow("less than 500 MB of disk space is free; new work is paused")


def _sha(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _snapshot(source: Path, target: Path) -> None:
    # the SQLite backup API gives a consistent copy that includes write-ahead data
    with closing(sqlite3.connect(source)) as a, closing(sqlite3.connect(target)) as b:
        a.backup(b)


def backup(
    database_url: str, checkpoint_db: Path, knowledge_dir: str | Path, out: Path,
    postmortems: Path | None = None,
) -> Path:  # fmt: skip
    name = make_url(database_url).database
    if not name or not Path(name).is_file():
        raise OperationError("the application database does not exist")
    folder = out / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    folder.mkdir(parents=True)
    _snapshot(Path(name), folder / "opspilot.db")
    if checkpoint_db.is_file():
        _snapshot(checkpoint_db, folder / "checkpoints.db")
    shutil.copytree(knowledge_dir, folder / "knowledge")
    if postmortems and postmortems.is_dir():
        shutil.copytree(postmortems, folder / "postmortems")
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    listing = {p.relative_to(folder).as_posix(): _sha(p) for p in files}
    (folder / "backup.json").write_text(json.dumps({"files": listing}, indent=1), encoding="utf-8")
    return folder


def restore(folder: Path, target: Path) -> None:
    """Restore into an empty directory. Live data is never overwritten."""
    if target.exists() and any(target.iterdir()):
        raise OperationError("the restore target must be an empty directory")
    try:
        files = json.loads((folder / "backup.json").read_text(encoding="utf-8"))["files"]
    except (OSError, ValueError, KeyError):
        raise OperationError("this folder is not an OpsPilot backup") from None
    root = folder.resolve()
    for name, digest in files.items():
        source = (folder / name).resolve()
        if not source.is_relative_to(root) or not source.is_file() or _sha(source) != digest:
            raise OperationError(f"checksum mismatch in backup file {name}")
    for name in files:
        out = target / name
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(folder / name, out)


def apply_retention(engine: Engine, days: int) -> list[str]:
    """Delete raw telemetry of old runs. Evidence and reports keep their own snapshots."""
    limit = now_us() - days * DAY_US
    busy = (
        select(m.Incident.run_id)
        .join(m.Investigation, m.Investigation.incident_id == m.Incident.incident_id)
        .where(m.Investigation.status.in_(BUSY))
    )
    removed = []
    with session_scope(engine) as s:
        for run in s.scalars(
            select(m.IngestionRun).where(
                m.IngestionRun.created_us < limit, m.IngestionRun.status != "EXPIRED",
                m.IngestionRun.run_id.not_in(busy),
            )
        ):  # fmt: skip
            delete_run_telemetry(s, run.run_id)
            run.status = "EXPIRED"
            audit(s, "retention", run.run_id, "telemetry.expire")
            removed.append(run.run_id)
    return removed


def delete_run(engine: Engine, checkpoint_db: Path, run_id: str) -> dict[str, int]:
    """Erase a run and everything derived from it, including reports and checkpoints."""
    with session_scope(engine) as s:
        run = s.get(m.IngestionRun, run_id)
        if run is None:
            raise OperationError(f"unknown run {run_id}")
        incidents = list(
            s.scalars(select(m.Incident.incident_id).where(m.Incident.run_id == run_id))
        )
        invs = list(
            s.scalars(
                select(m.Investigation.investigation_id).where(
                    m.Investigation.incident_id.in_(incidents)
                )
            )
        )
        active = select(func.count()).select_from(m.Job)
        if s.scalar(active.where(m.Job.investigation_id.in_(invs), m.Job.status == "RUNNING")):
            raise OperationError("an investigation of this run is still running")
        reports = select(m.Report.report_id).where(m.Report.investigation_id.in_(invs))
        s.execute(delete(m.Review).where(m.Review.report_id.in_(reports)))
        for model in (m.Report, m.Evidence, m.ToolCall, m.InvestigationEvent, m.Job):
            s.execute(delete(model).where(model.investigation_id.in_(invs)))
        s.execute(delete(m.Investigation).where(m.Investigation.investigation_id.in_(invs)))
        s.execute(delete(m.IncidentAlert).where(m.IncidentAlert.incident_id.in_(incidents)))
        s.execute(delete(m.IncidentEvent).where(m.IncidentEvent.incident_id.in_(incidents)))
        s.execute(delete(m.Alert).where(m.Alert.run_id == run_id))
        s.execute(delete(m.Incident).where(m.Incident.run_id == run_id))
        delete_run_telemetry(s, run_id)
        s.delete(run)
        audit(s, "operator", run_id, "run.delete")
    if checkpoint_db.is_file():
        with closing(sqlite3.connect(checkpoint_db)) as c, c:
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in tables & {"checkpoints", "writes"}:
                c.executemany(f"DELETE FROM {table} WHERE thread_id = ?", [(i,) for i in invs])  # noqa: S608
    return {"incidents": len(incidents), "investigations": len(invs)}
