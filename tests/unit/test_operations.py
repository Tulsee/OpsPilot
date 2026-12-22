import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import func, select, update

from opspilot import operations as ops
from opspilot.cli import main
from opspilot.storage import models as m
from opspilot.storage.db import create_db_engine, session_scope


def count(engine, model):
    with session_scope(engine) as s:
        return s.scalar(select(func.count()).select_from(model))


def test_backup_includes_wal_data_and_restores_elsewhere(lab_db, tmp_path):
    engine, _, _ = lab_db("S00")
    with session_scope(engine) as s:  # stays in the WAL while the engine is open
        s.add(m.AuditEvent(at_us=1, actor="t", resource="r", action="a", result="ok", detail={}))
    cp = tmp_path / "cp.db"
    with sqlite3.connect(cp) as c:
        c.execute("create table t(x)")
    folder = ops.backup(str(engine.url), cp, "knowledge", tmp_path / "backups")
    target = tmp_path / "restored"
    ops.restore(folder, target)
    other = create_db_engine(f"sqlite:///{(target / 'opspilot.db').as_posix()}")
    assert count(other, m.AuditEvent) == count(engine, m.AuditEvent) >= 1
    assert count(other, m.MetricSample) == count(engine, m.MetricSample) > 0
    other.dispose()
    assert (target / "knowledge").is_dir() and (target / "checkpoints.db").exists()
    with pytest.raises(ops.OperationError, match="empty"):
        ops.restore(folder, target)  # never overwrites


def test_restore_refuses_damaged_backup(lab_db, tmp_path):
    engine, _, _ = lab_db("S00")
    folder = ops.backup(str(engine.url), tmp_path / "none.db", "knowledge", tmp_path / "b")
    with (folder / "opspilot.db").open("ab") as f:
        f.write(b"x")
    with pytest.raises(ops.OperationError, match="checksum"):
        ops.restore(folder, tmp_path / "r")


def test_retention_removes_old_telemetry_but_keeps_run_record(lab_db):
    engine, s, _ = lab_db("S00")
    assert ops.apply_retention(engine, days=7) == []
    with session_scope(engine) as db:
        db.execute(update(m.IngestionRun).values(created_us=1))
    assert ops.apply_retention(engine, days=7) == [s.run_id]
    assert count(engine, m.MetricSample) == 0
    with session_scope(engine) as db:
        assert db.get(m.IngestionRun, s.run_id).status == "EXPIRED"
    assert ops.apply_retention(engine, days=7) == []


def test_delete_run_erases_everything_derived(lab_db, catalog, tmp_path):
    engine, s, _ = lab_db("S00")
    ops.delete_run(engine, tmp_path / "none.db", s.run_id)
    assert count(engine, m.MetricSample) == count(engine, m.IngestionRun) == 0
    with pytest.raises(ops.OperationError):
        ops.delete_run(engine, tmp_path / "none.db", s.run_id)


def test_low_disk_blocks_new_work(monkeypatch, tmp_path):
    ops.require_space(tmp_path)
    usage = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(ops.shutil, "disk_usage", lambda _: usage._replace(free=10))
    with pytest.raises(ops.StorageLow):
        ops.require_space(tmp_path)


@pytest.fixture
def env(monkeypatch, tmp_path):
    values = {"DATABASE_URL": f"sqlite:///{(tmp_path / 'o.db').as_posix()}", "CHECKPOINT_DB": tmp_path / "cp.db",
              "INDEX_DIR": tmp_path / "idx", "DATA_ROOT": tmp_path / "data", "LLM_ENABLED": "false",
              "EMBEDDING_MODEL": "hash"}  # fmt: skip
    for k, v in values.items():
        monkeypatch.setenv(k, str(v))
    monkeypatch.setattr(
        "opspilot.settings.Settings.model_config", {"env_file": None, "extra": "ignore"}
    )
    return tmp_path


def test_cli_ingest_replay_investigate(env, sessions, capsys):
    s, manifest, root = sessions("S03")
    shutil.copytree(root / "raw" / s.run_id, env / "data" / "raw" / s.run_id)
    (env / "data" / "manifests").mkdir()
    local = shutil.copy(manifest, env / "data" / "manifests")
    assert main(["index-knowledge", "--source", "knowledge"]) == 0
    assert main(["ingest", "--manifest", str(local)]) == 0
    assert main(["ingest", "--manifest", str(local)]) == 0  # idempotent
    capsys.readouterr()
    assert main(["replay", "--run-id", s.run_id]) == 0
    incident = json.loads(capsys.readouterr().out)["incidents"][0]
    assert main(["investigate", "--incident-id", incident, "--mode", "playbook"]) == 0
    out = capsys.readouterr().out
    assert "db_pool_contention" in out and "awaiting review" in out.lower()


def test_cli_errors_are_actionable(env, capsys):
    assert main(["replay", "--run-id", "nope"]) == 2
    assert "nope" in capsys.readouterr().err
    assert main(["ingest", "--manifest", "missing.json"]) == 2
    assert main(["doctor"]) in (0, 1)
    assert "database" in capsys.readouterr().out


def test_installed_command_finds_the_lab(env):
    exe = Path(sys.executable).parent / "opspilot"
    r = subprocess.run(
        [exe, "demo", "--scenario", "S00"], capture_output=True, text=True, timeout=120
    )
    assert r.returncode == 0, r.stderr[-500:]
    assert "incidents none" in r.stdout
