import json

import pytest
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import IntegrityError

from lab.export import write_session
from lab.runner import simulate_session
from opspilot.ingestion.manifest import ManifestError, write_manifest
from opspilot.ingestion.pipeline import ingest_manifest
from opspilot.storage import models as m
from opspilot.storage.db import session_scope


def count(engine, table):
    with engine.connect() as c:
        return c.scalar(select(func.count()).select_from(table))


def test_migrations_create_every_planned_table(engine):
    tables = set(inspect(engine).get_table_names())
    assert set(m.Base.metadata.tables) <= tables
    with engine.connect() as c:
        assert c.scalar(text("PRAGMA foreign_keys")) == 1
        assert c.scalar(text("PRAGMA journal_mode")) == "wal"


def test_reingestion_is_idempotent(engine, catalog, sessions):
    s, manifest, root = sessions("S00")
    first = ingest_manifest(engine, manifest, root, catalog)
    rows = {t: count(engine, t) for t in (m.Log, m.MetricSample, m.SpanRow, m.ChangeEventRow)}
    assert rows[m.Log] == len(s.logs) and rows[m.MetricSample] == len(s.metrics)
    second = ingest_manifest(engine, manifest, root, catalog)
    assert {t: count(engine, t) for t in rows} == rows
    assert first.status == second.status == "complete"
    assert second.inserted == 0


def _custom(root, run, logs):
    d = root / "raw" / run
    d.mkdir(parents=True)
    (d / "logs.jsonl").write_text("\n".join(logs) + "\n", encoding="utf-8")
    return write_manifest(root, run, "local-demo", "synthetic_lab", {"logs": "logs.jsonl"})


def _log(**kw):
    return json.dumps(
        {
            "event_id": "l1",
            "run_id": "run-x",
            "event_time": "2026-12-01T10:00:00Z",
            "observed_at": "2026-12-01T10:00:01Z",
            "service": "orders",
            "environment": "local-demo",
            "severity": "ERROR",
            "message": "boom",
            "source_kind": "synthetic_lab",
            **kw,
        }
    )


def test_bad_records_are_counted_without_retaining_content(engine, catalog, tmp_path):
    manifest = _custom(
        tmp_path,
        "run-x",
        [
            _log(message="password=hunter2-not-real failed"),
            _log(event_id="l2", message="same text"),
            _log(event_id="l3", message="same text"),
            _log(event_id="l4", event_time="2026-12-01T10:00:00"),
            _log(event_id="l5", service="intruder"),
            _log(event_id="l6", run_id="run-other"),
            _log(event_id="l7", environment="production"),
            "{not json",
            "x" * 100_000,
        ],
    )
    result = ingest_manifest(engine, manifest, tmp_path, catalog)
    assert result.inserted == 3  # identical messages with distinct ids are both kept
    assert sum(result.rejected.values()) == 6
    with engine.connect() as c:
        dump = " ".join(str(r) for r in c.execute(select(m.Log))) + str(
            c.execute(select(m.IngestionRun)).all()
        )
    assert "hunter2" not in dump and "intruder" not in dump


def test_ingestion_resumes_from_cursor(engine, catalog, tmp_path):
    s = simulate_session("S00", seed=2, warmup_s=60, fault_s=60, cooldown_s=0)
    manifest = write_session(s, tmp_path)

    class Stop(Exception):
        pass

    def crash(kind, done):
        if kind == "metrics" and done >= 200:
            raise Stop

    with pytest.raises(Stop):
        ingest_manifest(engine, manifest, tmp_path, catalog, batch_size=100, on_batch=crash)
    with engine.connect() as c:
        assert c.scalar(select(m.IngestionRun.status)) == "running"
    result = ingest_manifest(engine, manifest, tmp_path, catalog, batch_size=100)
    assert result.status == "complete"
    assert result.skipped >= 200
    assert count(engine, m.MetricSample) == len(s.metrics)


def test_changed_manifest_for_same_run_is_refused(engine, catalog, tmp_path):
    ingest_manifest(engine, _custom(tmp_path, "run-x", [_log()]), tmp_path, catalog)
    (tmp_path / "raw/run-x/logs.jsonl").write_text(_log(event_id="zz") + "\n")
    changed = write_manifest(
        tmp_path, "run-x", "local-demo", "synthetic_lab", {"logs": "logs.jsonl"}
    )
    with pytest.raises(ManifestError, match="different content"):
        ingest_manifest(engine, changed, tmp_path, catalog)


def test_evidence_rows_are_immutable(engine):
    with session_scope(engine) as s:
        s.execute(text("PRAGMA foreign_keys=OFF"))
    with engine.connect() as c:
        c.exec_driver_sql("PRAGMA foreign_keys=OFF")
        c.execute(
            m.Evidence.__table__.insert().values(
                investigation_id="i",
                evidence_id="E01",
                kind="k",
                source="s",
                source_kind="x",
                as_of_us=1,
                status="ok",
                facts={},
                query_id="q",
                digest="d",
                tool="t",
                created_us=1,
            )
        )
        with pytest.raises(IntegrityError, match="immutable"):
            c.execute(text("UPDATE evidence SET status='bad'"))
