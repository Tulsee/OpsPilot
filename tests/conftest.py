import shutil
from pathlib import Path

import pytest

from lab.export import write_session
from lab.runner import simulate_session
from opspilot.catalog import load_catalog
from opspilot.storage.db import create_db_engine, migrate

SHORT = {"warmup_s": 420, "fault_s": 240, "cooldown_s": 120}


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
