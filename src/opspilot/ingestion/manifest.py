"""Runtime-safe run manifests: real digests, confined paths, bounded sizes."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, ValidationError

from opspilot.schemas.common import OpaqueId, ServiceName, SourceKind, StrictModel

SCHEMA_VERSION: Literal["1.0"] = "1.0"
MAX_FILE_BYTES = 512 * 1024 * 1024
Kind = Literal["logs", "metrics", "spans", "changes"]


class ManifestError(ValueError):
    pass


class ManifestFile(StrictModel):
    kind: Kind
    path: str = Field(max_length=200)
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class Manifest(StrictModel):
    schema_version: Literal["1.0"]
    run_id: OpaqueId
    environment: ServiceName
    source_kind: SourceKind
    timezone: Literal["UTC"]
    files: list[ManifestFile] = Field(min_length=1, max_length=20)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def resolve_file(run_dir: Path, relative: str) -> Path:
    pure = PurePosixPath(relative)
    if pure.is_absolute() or ".." in pure.parts or ":" in relative or "\\" in relative:
        raise ManifestError("file path must be relative to the run directory")
    if pure.suffix not in {".jsonl", ".parquet"}:
        raise ManifestError("unsupported file type")
    target = (run_dir / pure).resolve()
    if not target.is_relative_to(run_dir.resolve()):
        raise ManifestError("file path escapes the run directory")
    return target


def write_manifest(
    data_root: Path, run_id: str, environment: str, source_kind: str, files: dict[Kind, str]
) -> Path:
    run_dir = data_root / "raw" / run_id
    manifest = Manifest(
        schema_version=SCHEMA_VERSION,
        run_id=run_id,
        environment=environment,
        source_kind=source_kind,  # type: ignore[arg-type]
        timezone="UTC",
        files=[
            ManifestFile(kind=k, path=p, sha256=sha256_file(run_dir / p)) for k, p in files.items()
        ],
    )
    out = data_root / "manifests" / f"{run_id}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(manifest.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return out


def load_manifest(path: Path, data_root: Path) -> Manifest:
    """Parse and fully verify a manifest before anything is ingested."""
    if path.stat().st_size > 1_000_000:
        raise ManifestError("manifest too large")
    try:
        manifest = Manifest.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (ValidationError, json.JSONDecodeError) as exc:
        raise ManifestError(f"invalid manifest: {type(exc).__name__}") from exc
    run_dir = data_root / "raw" / manifest.run_id
    for f in manifest.files:
        target = resolve_file(run_dir, f.path)
        if not target.is_file():
            raise ManifestError(f"missing file for {f.kind}")
        if target.stat().st_size > MAX_FILE_BYTES:
            raise ManifestError(f"{f.kind} file too large")
        if sha256_file(target) != f.sha256:
            raise ManifestError(f"sha256 mismatch for {f.kind}")
    return manifest
