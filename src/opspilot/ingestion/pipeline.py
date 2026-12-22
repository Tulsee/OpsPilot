"""validate -> redact -> deduplicate -> store, resumable and idempotent."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import ValidationError
from sqlalchemy import Engine, delete, insert
from sqlalchemy.orm import Session

from opspilot.catalog import Catalog
from opspilot.ingestion.adapters import BadRecord, open_adapter
from opspilot.ingestion.manifest import (
    Kind,
    Manifest,
    ManifestError,
    load_manifest,
    resolve_file,
    sha256_file,
)
from opspilot.ingestion.sanitize import filter_attributes, redact
from opspilot.ingestion.templates import UNKNOWN, LogTemplater
from opspilot.schemas.telemetry import ChangeEvent, LogRecord, MetricSample, Span
from opspilot.storage import models as m
from opspilot.storage.db import now_us, session_scope
from opspilot.timeutil import to_us

LATENESS_SECONDS = 15
Row = dict[str, Any]


@dataclass
class IngestResult:
    run_id: str
    status: str = "running"
    inserted: int = 0
    skipped: int = 0
    rejected: Counter[str] = field(default_factory=Counter)
    out_of_order: int = 0


def sync_catalog(session: Session, catalog: Catalog) -> None:
    for s in catalog.services:
        session.merge(
            m.Service(
                id=s.id,
                environment=catalog.environment,
                owner=s.owner,
                criticality=s.criticality,
                active=True,
                topology_version=catalog.topology_version,
            )
        )
        for dep in s.dependencies:
            session.merge(
                m.DependencyEdge(
                    source=s.id,
                    target=dep,
                    topology_version=catalog.topology_version,
                    origin="declared",
                    valid_from_us=to_us(catalog.valid_from),
                )
            )


def _common(r: LogRecord | MetricSample | Span | ChangeEvent) -> Row:
    return {
        "run_id": r.run_id,
        "environment": r.environment,
        "service": r.service,
        "observed_us": to_us(r.observed_at),
        "source_kind": r.source_kind,
    }


def _log_row(raw: Row, templater: LogTemplater | None) -> Row:
    raw = {
        **raw,
        "message": redact(str(raw.get("message", "")))[:4000],
        "attributes": filter_attributes(raw.get("attributes")),
    }
    r = LogRecord.model_validate(raw)
    template = r.event_code or (templater.template_id(r.message) if templater else UNKNOWN)
    return {
        **_common(r), "event_id": r.event_id, "event_us": to_us(r.event_time),
        "severity": r.severity, "event_code": r.event_code, "template_id": template,
        "message": r.message, "trace_id": r.trace_id, "attributes": r.attributes,
    }  # fmt: skip


def _metric_row(raw: Row, _: LogTemplater | None) -> Row:
    r = MetricSample.model_validate({**raw, "labels": filter_attributes(raw.get("labels"))})
    return {
        **_common(r), "sample_id": r.sample_id, "series_id": r.series_id,
        "event_us": to_us(r.event_time), "metric": r.metric, "statistic": r.statistic,
        "unit": r.unit, "value": r.value, "labels": r.labels, "bucket_le": r.bucket_le,
    }  # fmt: skip


def _span_row(raw: Row, _: LogTemplater | None) -> Row:
    raw = {
        **raw,
        "operation": redact(str(raw.get("operation", "")))[:128],
        "attributes": filter_attributes(raw.get("attributes")),
    }
    r = Span.model_validate(raw)
    return {
        **_common(r), "trace_id": r.trace_id, "span_id": r.span_id,
        "parent_span_id": r.parent_span_id, "operation": r.operation,
        "start_us": to_us(r.start_time), "end_us": to_us(r.end_time), "status": r.status,
        "attributes": r.attributes,
    }  # fmt: skip


def _change_row(raw: Row, _: LogTemplater | None) -> Row:
    r = ChangeEvent.model_validate({**raw, "summary": redact(str(raw.get("summary", "")))[:500]})
    return {
        **_common(r), "change_id": r.change_id, "event_us": to_us(r.event_time),
        "version": r.version, "summary": r.summary,
    }  # fmt: skip


_KINDS: dict[Kind, tuple[Any, Callable[[Row, LogTemplater | None], Row], str]] = {
    "logs": (m.Log, _log_row, "event_us"),
    "metrics": (m.MetricSample, _metric_row, "event_us"),
    "spans": (m.SpanRow, _span_row, "start_us"),
    "changes": (m.ChangeEventRow, _change_row, "event_us"),
}


def _reason(exc: ValidationError) -> str:
    err = exc.errors(include_input=False, include_context=False, include_url=False)[0]
    where = str(err["loc"][0]) if err["loc"] else "record"
    return f"{where}:{err['type']}"[:80]


class RunScope(NamedTuple):
    run_id: str
    environment: str


def normalise(
    kind: Kind,
    raw: Row,
    manifest: Manifest | RunScope,
    catalog: Catalog,
    templater: LogTemplater | None,
) -> Row:
    """Return a storable row or raise BadRecord with a content-free reason."""
    if raw.get("run_id") != manifest.run_id:
        raise BadRecord("run_mismatch")
    if raw.get("environment") != manifest.environment:
        raise BadRecord("environment_mismatch")
    if raw.get("service") not in catalog.ids:
        raise BadRecord("unknown_service")
    try:
        return _KINDS[kind][1](raw, templater)
    except ValidationError as exc:
        raise BadRecord(_reason(exc)) from None


def store_rows(session: Session, kind: Kind, rows: list[Row]) -> int:
    if not rows:
        return 0
    result = session.connection().execute(
        insert(_KINDS[kind][0].__table__).prefix_with("OR IGNORE"), rows
    )
    return max(0, result.rowcount)


def _start(engine: Engine, manifest: Manifest, digest: str, catalog: Catalog) -> dict[str, Any]:
    with session_scope(engine) as s:
        sync_catalog(s, catalog)
        run = s.get(m.IngestionRun, manifest.run_id)
        if run is None:
            run = m.IngestionRun(
                run_id=manifest.run_id,
                environment=manifest.environment,
                source_kind=manifest.source_kind,
                manifest_sha256=digest,
                status="running",
                cursor={},
                counts={},
                created_us=now_us(),
            )
            s.add(run)
        elif run.manifest_sha256 != digest:
            raise ManifestError("run was already ingested with different content")
        return {"cursor": dict(run.cursor), "status": run.status}


def ingest_manifest(
    engine: Engine,
    manifest_path: Path,
    data_root: Path,
    catalog: Catalog,
    templater: LogTemplater | None = None,
    batch_size: int = 2000,
    on_batch: Callable[[str, int], None] | None = None,
) -> IngestResult:
    manifest = load_manifest(manifest_path, data_root)
    state = _start(engine, manifest, sha256_file(manifest_path), catalog)
    result = IngestResult(manifest.run_id)
    cursor: dict[str, int] = state["cursor"]
    if state["status"] == "complete":
        result.status, result.skipped = "complete", sum(cursor.values())
        return result
    for f in manifest.files:
        _ingest_file(
            engine, manifest, catalog, templater, f.kind,
            open_adapter(resolve_file(data_root / "raw" / manifest.run_id, f.path)).records(),
            cursor, result, batch_size, on_batch,
        )  # fmt: skip
    with session_scope(engine) as s:
        run = s.get_one(m.IngestionRun, manifest.run_id)
        run.status = result.status = "complete"
        if run.end_us is not None:
            run.watermark_us = run.end_us - LATENESS_SECONDS * 1_000_000
    return result


def _ingest_file(
    engine: Engine,
    manifest: Manifest,
    catalog: Catalog,
    templater: LogTemplater | None,
    kind: Kind,
    records: Iterable[Row | BadRecord],
    cursor: dict[str, int],
    result: IngestResult,
    batch_size: int,
    on_batch: Callable[[str, int], None] | None,
) -> None:
    done, seen = cursor.get(kind, 0), 0
    rows: list[Row] = []
    rejected: Counter[str] = Counter()
    time_column = _KINDS[kind][2]
    latest = 0

    def flush() -> None:
        nonlocal rejected
        if seen <= done and not rows:
            return
        with session_scope(engine) as s:
            inserted = store_rows(s, kind, rows)
            run = s.get_one(m.IngestionRun, manifest.run_id)
            cursor[kind] = seen
            run.cursor = dict(cursor)
            counts = Counter(run.counts)
            counts[f"{kind}_inserted"] += inserted
            for reason, n in rejected.items():
                counts[f"rejected:{kind}:{reason}"] += n
            run.counts = dict(counts)
            if rows:
                run.start_us = min([r[time_column] for r in rows] + [run.start_us or 2**62])
                run.end_us = max([r["observed_us"] for r in rows] + [run.end_us or 0])
        result.inserted += inserted
        result.rejected.update(rejected)
        rows.clear()
        rejected = Counter()
        if on_batch:
            on_batch(kind, seen)

    for raw in records:
        seen += 1
        if seen <= done:
            result.skipped += 1
            continue
        try:
            if isinstance(raw, BadRecord):
                raise raw
            row = normalise(kind, raw, manifest, catalog, templater)
        except BadRecord as bad:
            rejected[str(bad)] += 1
        else:
            result.out_of_order += row[time_column] < latest
            latest = max(latest, row[time_column])
            rows.append(row)
        if seen % batch_size == 0:
            flush()
    flush()


def delete_run_telemetry(session: Session, run_id: str) -> None:
    for model in (m.Log, m.MetricSample, m.SpanRow, m.ChangeEventRow, m.FeatureWindow):
        session.execute(delete(model).where(model.run_id == run_id))  # type: ignore[attr-defined]
