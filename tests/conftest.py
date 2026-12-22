import os
import pickle
import shutil
from pathlib import Path

import pytest

from lab.export import write_session
from lab.runner import simulate_session
from opspilot.catalog import load_catalog
from opspilot.detection.replay import build_features
from opspilot.ingestion.pipeline import ingest_manifest
from opspilot.storage.db import create_db_engine, migrate
from opspilot.telemetry.repository import TelemetryRepository

SHORT = {"warmup_s": 300, "fault_s": 240, "cooldown_s": 300}


@pytest.fixture(scope="session")
def template_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "template.db"
    migrate(f"sqlite:///{path.as_posix()}")
    return path


@pytest.fixture
def db_url(template_db, tmp_path):
    path = tmp_path / "test.db"
    shutil.copy(template_db, path)
    return f"sqlite:///{path.as_posix()}"


@pytest.fixture
def engine(db_url):
    e = create_db_engine(db_url)
    yield e
    e.dispose()


@pytest.fixture(scope="session")
def catalog():
    return load_catalog("configs/services.yaml")


@pytest.fixture(scope="session")
def sessions(tmp_path_factory):
    """Lazily simulated lab sessions, exported once per test worker."""
    root: Path = tmp_path_factory.mktemp("data")
    cache = {}

    def get(scenario, seed=11):
        if (scenario, seed) not in cache:
            s = simulate_session(scenario, seed=seed, **SHORT)
            cache[scenario, seed] = (s, write_session(s, root), root)
        return cache[scenario, seed]

    return get


@pytest.fixture(scope="session")
def prepared(tmp_path_factory, template_db, catalog, sessions):
    """Ingest and featurise each scenario once, shared by all xdist workers.

    Returns (session, database file, feature rows). Tests copy the file, never write to it.
    """
    base = tmp_path_factory.getbasetemp()
    shared = (base.parent if os.environ.get("PYTEST_XDIST_WORKER") else base) / "prepared"
    shared.mkdir(exist_ok=True)

    def get(scenario):
        final = shared / scenario
        if not final.exists():
            work = tmp_path_factory.mktemp("prep")
            s, manifest, root = sessions(scenario)
            db = work / "run.db"
            shutil.copy(template_db, db)
            engine = create_db_engine(f"sqlite:///{db.as_posix()}")
            ingest_manifest(engine, manifest, root, catalog)
            rows = build_features(TelemetryRepository(engine), catalog, s.run_id)
            with engine.connect() as c:
                c.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
            engine.dispose()
            (work / "meta.pickle").write_bytes(pickle.dumps((s, rows)))
            try:
                work.rename(final)
            except OSError:  # another worker finished first with identical content
                pass
        s, rows = pickle.loads((final / "meta.pickle").read_bytes())  # noqa: S301
        return s, final / "run.db", rows

    return get


@pytest.fixture
def lab_db(prepared, tmp_path):
    """Private copy of a prepared scenario database: (engine, session, feature rows)."""
    engines = []

    def get(scenario):
        s, db, rows = prepared(scenario)
        target = tmp_path / f"{scenario}.db"
        shutil.copy(db, target)
        engines.append(create_db_engine(f"sqlite:///{target.as_posix()}"))
        return engines[-1], s, rows

    yield get
    for e in engines:
        e.dispose()
