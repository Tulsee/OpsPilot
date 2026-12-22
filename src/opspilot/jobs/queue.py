"""SQLite-backed queue with leases, bounded retries and idempotent requests."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, func, or_, select, update
from sqlalchemy.orm import Session

from opspilot.investigation import add_event, add_investigation
from opspilot.storage import models as m
from opspilot.storage.db import audit, now_us, session_scope
from opspilot.timeutil import iso
from opspilot.tools.config import AgentConfig
from opspilot.tools.ledger import digest

MAX_ATTEMPTS = 3


class IdempotencyConflict(RuntimeError):
    """The key was already used for a different request."""


class QueueFull(RuntimeError):
    pass


@dataclass(frozen=True)
class Accepted:
    investigation_id: str
    created: bool


class JobQueue:
    def __init__(
        self, engine: Engine, cfg: AgentConfig, max_queued: int = 10, lease_seconds: float = 60
    ) -> None:
        self.engine, self.cfg, self.max_queued = engine, cfg, max_queued
        self.lease_us = int(lease_seconds * 1_000_000)

    # -- producers ----------------------------------------------------------

    def enqueue(
        self, s: Session, kind: str, key: str, request: Any, investigation_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> m.Job:  # fmt: skip
        job = m.Job(
            job_id=f"job-{uuid.uuid4().hex[:12]}", kind=kind, investigation_id=investigation_id,
            status="QUEUED", idempotency_key=key, request_hash=digest(request),
            payload=payload or {}, created_us=now_us(),
        )  # fmt: skip
        s.add(job)
        s.flush()
        return job

    def existing(self, s: Session, key: str, request: Any) -> m.Job | None:
        job = s.scalar(select(m.Job).where(m.Job.idempotency_key == key))
        if job is not None and job.request_hash != digest(request):
            raise IdempotencyConflict("idempotency key was used for a different request")
        return job

    def request_investigation(
        self, incident_id: str, as_of: datetime, mode: str, actor: str, key: str
    ) -> Accepted:
        request = [incident_id, iso(as_of), mode, actor]
        scoped = f"investigate:{actor}:{key}"
        with session_scope(self.engine) as s:
            if (job := self.existing(s, scoped, request)) and job.investigation_id:
                return Accepted(job.investigation_id, False)
            waiting = s.scalar(
                select(func.count())
                .select_from(m.Job)
                .where(m.Job.status.in_(("QUEUED", "RUNNING")))
            )
            if (waiting or 0) >= self.max_queued:
                raise QueueFull("too many investigations are already queued")
            inv = add_investigation(s, incident_id, as_of, mode, self.cfg, actor)
            self.enqueue(s, "investigate", scoped, request, inv)
            return Accepted(inv, True)

    def cancel(self, investigation_id: str, actor: str) -> str:
        """Request cancellation. A model call already in progress finishes first."""
        with session_scope(self.engine) as s:
            inv = s.get(m.Investigation, investigation_id)
            if inv is None:
                raise KeyError(investigation_id)
            if inv.status in ("QUEUED", "RUNNING") and not inv.cancel_requested:
                inv.cancel_requested = True
                add_event(s, investigation_id, inv.stage, f"Cancellation requested by {actor}")
                audit(s, actor, investigation_id, "investigation.cancel")
            return inv.status

    # -- consumer -----------------------------------------------------------

    def claim(self, owner: str) -> m.Job | None:
        """Atomically take the oldest runnable job, including one whose lease expired."""
        now = now_us()
        runnable = or_(
            m.Job.status == "QUEUED", (m.Job.status == "RUNNING") & (m.Job.lease_until_us < now)
        )
        with session_scope(self.engine) as s:
            while True:
                job_id = s.scalar(
                    select(m.Job.job_id)
                    .where(runnable)
                    .order_by(m.Job.created_us, m.Job.job_id)
                    .limit(1)
                )
                if job_id is None:
                    return None
                taken = s.connection().execute(
                    update(m.Job)
                    .where(m.Job.job_id == job_id, runnable)
                    .values(
                        status="RUNNING", lease_owner=owner, lease_until_us=now + self.lease_us,
                        attempts=m.Job.attempts + 1,
                    )
                )  # fmt: skip
                if taken.rowcount != 1:
                    continue
                job = s.get_one(m.Job, job_id, populate_existing=True)
                if job.attempts > MAX_ATTEMPTS:
                    self._fail(s, job, "retry_limit")
                    continue
                return job

    def renew(self, job_id: str, owner: str) -> bool:
        with session_scope(self.engine) as s:
            r = s.connection().execute(
                update(m.Job)
                .where(
                    m.Job.job_id == job_id, m.Job.lease_owner == owner, m.Job.status == "RUNNING"
                )
                .values(lease_until_us=now_us() + self.lease_us)
            )
            return r.rowcount == 1

    def complete(self, job_id: str, owner: str | None = None) -> None:
        with session_scope(self.engine) as s:
            job = s.get_one(m.Job, job_id)
            if owner is not None and job.lease_owner != owner:
                return  # the lease expired and another worker owns the job now
            job.status, job.lease_owner, job.lease_until_us = "DONE", None, None

    def retry_or_fail(self, job_id: str, reason: str) -> bool:
        """Return True when the job will be retried."""
        with session_scope(self.engine) as s:
            job = s.get_one(m.Job, job_id)
            if job.attempts >= MAX_ATTEMPTS:
                self._fail(s, job, reason)
                return False
            job.status, job.lease_owner, job.lease_until_us = "QUEUED", None, None
            job.error = reason[:500]
            return True

    @staticmethod
    def _fail(s: Session, job: m.Job, reason: str) -> None:
        job.status, job.error, job.lease_until_us = "FAILED", reason[:500], None
        if job.investigation_id:
            inv = s.get_one(m.Investigation, job.investigation_id)
            inv.status, inv.error, inv.finished_us = "FAILED", reason[:500], now_us()
            add_event(s, inv.investigation_id, "failed", f"Investigation failed ({reason})")
