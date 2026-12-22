"""CI checks that tests do not cover: migration drift, API contract drift, committed junk."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from opspilot.api.app import create_app
from opspilot.settings import Settings
from opspilot.storage.db import create_db_engine, migrate
from opspilot.storage.models import Base

MAX_BYTES = 1_500_000
SECRET = re.compile(rb"AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|ghp_[A-Za-z0-9]{36}|xox[bp]-[0-9]{8,}")  # fmt: skip


def migration_drift() -> list[str]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        url = f"sqlite:///{(Path(tmp) / 'x.db').as_posix()}"
        migrate(url)
        engine = create_db_engine(url)
        with engine.connect() as c:
            diff = compare_metadata(MigrationContext.configure(c), Base.metadata)
        engine.dispose()
    return [f"models and migrations differ: {d}" for d in diff]


def contract_drift() -> list[str]:
    committed = json.loads(Path("frontend/openapi.json").read_text(encoding="utf-8"))
    current = json.loads(json.dumps(create_app(Settings(_env_file=None)).openapi()))  # type: ignore[call-arg]
    return [] if committed == current else ["frontend/openapi.json is out of date"]


def committed_junk(files: list[Path]) -> list[str]:
    problems = []
    for f in files:
        if not f.is_file():
            continue
        if f.stat().st_size > MAX_BYTES:
            problems.append(f"{f} is larger than {MAX_BYTES} bytes")
        if f.name == ".env" or f.suffix in {".db", ".gguf", ".joblib", ".pem", ".key"}:
            problems.append(f"{f} should not be committed")
        if SECRET.search(f.read_bytes()):
            problems.append(f"{f} looks like it contains a credential")
    return problems


if __name__ == "__main__":
    listed = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True)  # noqa: S607
    tracked = [Path(x) for x in listed.stdout.decode().split("\0") if x]
    found = migration_drift() + contract_drift() + committed_junk(tracked)
    print("\n".join(found) or "repository checks passed")
    sys.exit(bool(found))
