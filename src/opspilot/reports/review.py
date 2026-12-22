"""Human review: versioned, idempotent, auditable. Approval never executes anything."""

from __future__ import annotations

import copy
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from opspilot.ingestion.sanitize import redact
from opspilot.investigation import add_event
from opspilot.jobs.queue import IdempotencyConflict, JobQueue
from opspilot.observability import METRICS
from opspilot.schemas.common import StrictModel
from opspilot.storage import models as m
from opspilot.storage.db import audit, now_us, session_scope
from opspilot.timeutil import iso, to_us
from opspilot.tools.ledger import digest

DECISIONS = ("approve", "edit", "reject", "request_more_evidence")


class ReviewConflict(RuntimeError):
    pass


class ReviewInvalid(ValueError):
    pass


class FindingEdit(StrictModel):
    cause_id: str
    reasoning_summary: str
    supporting_evidence_ids: list[str]


def _edited(s: Session, report: m.Report, edits: Sequence[dict[str, Any]], actor: str) -> str:
    """Store edits as a new revision; the system text stays untouched."""
    payload = copy.deepcopy(report.payload)
    known = set(
        s.scalars(
            select(m.Evidence.evidence_id).where(
                m.Evidence.investigation_id == report.investigation_id
            )
        )
    )
    by_cause = {h["cause_id"]: h for h in payload["hypotheses"]}
    for raw in edits:
        e = FindingEdit.model_validate(raw)
        if e.cause_id not in by_cause:
            raise ReviewInvalid(f"report has no finding {e.cause_id[:64]}")
        if unknown := sorted(set(e.supporting_evidence_ids) - known):
            raise ReviewInvalid(f"unknown evidence: {', '.join(unknown)[:200]}")
        by_cause[e.cause_id].update(
            reasoning_summary=redact(e.reasoning_summary)[:600],
            supporting_evidence_ids=e.supporting_evidence_ids[:12],
            human_edited=True, model_text=False, edited_by=actor,
        )  # fmt: skip
    top = s.scalar(
        select(func.max(m.Report.revision)).where(
            m.Report.investigation_id == report.investigation_id
        )
    )
    revision = (top or 0) + 1
    report_id = f"{report.report_id.rsplit('-v', 1)[0]}-v{revision}"
    s.add(
        m.Report(
            report_id=report_id, investigation_id=report.investigation_id, revision=revision,
            disposition=report.disposition, status="draft", origin="human_edit", payload=payload,
            created_us=now_us(),
        )
    )  # fmt: skip
    return report_id


def submit_review(
    engine: Engine, queue: JobQueue, report_id: str, revision: int, reviewer: str, decision: str,
    note: str, key: str, edits: Sequence[dict[str, Any]] = (), as_of: datetime | None = None,
) -> str:  # fmt: skip
    """Record a decision and enqueue the resume job in one transaction."""
    if decision not in DECISIONS:
        raise ReviewInvalid("unknown decision")
    if decision == "reject" and not note.strip():
        raise ReviewInvalid("a reason is required to reject a report")
    if decision == "edit" and not edits:
        raise ReviewInvalid("an edit needs at least one changed finding")
    request = [
        report_id,
        revision,
        reviewer,
        decision,
        note,
        list(edits),
        iso(as_of) if as_of else None,
    ]
    scoped = f"review:{reviewer}:{key}"
    with session_scope(engine) as s:
        previous = s.scalar(select(m.Review).where(m.Review.idempotency_key == scoped))
        if previous:
            if previous.request_hash != digest(request):
                raise IdempotencyConflict("idempotency key was used for a different review")
            return previous.review_id
        report = s.get(m.Report, report_id)
        if report is None:
            raise KeyError(report_id)
        inv = s.get_one(m.Investigation, report.investigation_id)
        if report.revision != revision:
            raise ReviewConflict("report revision does not match")
        if inv.status != "AWAITING_REVIEW" or report.status != "draft":
            raise ReviewConflict("this report is not awaiting review")
        if as_of is not None and to_us(as_of) < inv.as_of_us:
            raise ReviewInvalid("a follow-up cutoff cannot be earlier than the first one")
        final_id = _edited(s, report, edits, reviewer) if decision == "edit" else report_id
        review_id = f"rev-{uuid.uuid4().hex[:12]}"
        payload = {
            "review_id": review_id, "decision": decision, "report_id": report_id,
            "final_report_id": final_id, "reviewer": reviewer,
            "as_of": iso(as_of) if as_of else None,
        }  # fmt: skip
        s.add(
            m.Review(
                review_id=review_id, report_id=report_id, report_revision=revision,
                reviewer=reviewer, decision=decision, note=redact(note)[:2000], payload=payload,
                idempotency_key=scoped, request_hash=digest(request), created_us=now_us(),
            )
        )  # fmt: skip
        inv.status, inv.stage = "QUEUED", "review_recorded"
        queue.enqueue(s, "resume", f"resume:{report_id}", payload, inv.investigation_id, payload)
        add_event(s, inv.investigation_id, "review_recorded", f"{reviewer} chose {decision}")
        audit(s, reviewer, report_id, f"report.{decision}")
    METRICS.reviews.labels(decision).inc()
    return review_id
