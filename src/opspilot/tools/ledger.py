"""Append-only evidence store, scoped to one investigation."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from opspilot.schemas.evidence import EvidenceDraft, EvidenceRecord
from opspilot.storage import models as m
from opspilot.storage.db import now_us, session_scope
from opspilot.timeutil import from_us, to_us


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def append(
    s: Session, investigation_id: str, source_kind: str, as_of_us: int, tool: str,
    drafts: Sequence[EvidenceDraft],
) -> list[str]:  # fmt: skip
    ids = []
    for d in drafts:
        prefix = "D" if d.kind == "document" else "E"
        n = s.scalar(
            select(func.count())
            .select_from(m.Evidence)
            .where(
                m.Evidence.investigation_id == investigation_id,
                m.Evidence.evidence_id.startswith(prefix),
            )
        )
        evidence_id = f"{prefix}{(n or 0) + 1:02d}"
        s.add(
            m.Evidence(
                investigation_id=investigation_id, evidence_id=evidence_id, kind=d.kind,
                source=d.source, source_kind=source_kind, service=d.service,
                window_start_us=to_us(d.window_start) if d.window_start else None,
                window_end_us=to_us(d.window_end) if d.window_end else None, as_of_us=as_of_us,
                status=d.status, facts=d.facts, query_id=d.query_id,
                digest=digest([d.kind, d.service, d.query_id, d.facts]), tool=tool,
                created_us=now_us(),
            )
        )  # fmt: skip
        s.flush()
        ids.append(evidence_id)
    return ids


def to_record(row: m.Evidence) -> EvidenceRecord:
    return EvidenceRecord(
        investigation_id=row.investigation_id, evidence_id=row.evidence_id, kind=row.kind,
        source=row.source, source_kind=row.source_kind, service=row.service,
        window_start=from_us(row.window_start_us) if row.window_start_us is not None else None,
        window_end=from_us(row.window_end_us) if row.window_end_us is not None else None,
        as_of=from_us(row.as_of_us), status=row.status,  # type: ignore[arg-type]
        facts=row.facts, query_id=row.query_id, digest=row.digest, tool=row.tool,
    )  # fmt: skip


class EvidenceLedger:
    def __init__(self, engine: Engine, investigation_id: str) -> None:
        self.engine, self.investigation_id = engine, investigation_id

    def get(self, evidence_id: str) -> EvidenceRecord:
        with session_scope(self.engine) as s:
            row = s.get(m.Evidence, (self.investigation_id, evidence_id))
            if row is None:
                raise KeyError(evidence_id)
            return to_record(row)

    def all(self) -> list[EvidenceRecord]:
        with session_scope(self.engine) as s:
            rows = s.scalars(
                select(m.Evidence)
                .where(m.Evidence.investigation_id == self.investigation_id)
                .order_by(m.Evidence.created_us, m.Evidence.evidence_id)
            )
            return [to_record(r) for r in rows]
