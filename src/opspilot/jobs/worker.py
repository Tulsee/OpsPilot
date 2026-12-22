"""One synchronous worker. Model calls never run inside an API request."""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from langgraph.types import Command

from opspilot.agent.graph import RECURSION_LIMIT
from opspilot.agent.steps import Cancelled
from opspilot.investigation import add_event
from opspilot.jobs.queue import JobQueue
from opspilot.knowledge.index import KnowledgeIndex
from opspilot.observability import METRICS
from opspilot.storage import models as m
from opspilot.storage.db import now_us, session_scope

log = logging.getLogger(__name__)


class Worker:
    def __init__(
        self, queue: JobQueue, graph: Any, index: KnowledgeIndex, knowledge: Sequence[Path]
    ) -> None:
        self.queue, self.graph, self.index, self.knowledge = queue, graph, index, knowledge
        self.engine = queue.engine
        self.owner = f"worker-{uuid.uuid4().hex[:8]}"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- loop ---------------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="opspilot-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)

    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _loop(self) -> None:
        try:  # loading the search model can take longer than a tool call may
            self.index.warm_up()
        except Exception:
            log.warning("search model could not be loaded; runbook search will be lexical")
        while not self._stop.is_set():
            try:
                busy = self.run_once()
            except Exception:
                log.exception("worker iteration failed")
                busy = False
            if not busy:
                self._stop.wait(0.5)

    def run_once(self) -> bool:
        job = self.queue.claim(self.owner)
        if job is None:
            return False
        if job.attempts == 1:
            METRICS.queue_wait.observe((now_us() - job.created_us) / 1e6)
        self.process(job)
        return True

    # -- one job ------------------------------------------------------------

    def process(self, job: m.Job) -> None:
        done = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(job.job_id, done), daemon=True)
        beat.start()
        try:
            if job.kind == "index":
                self.index.build(*self.knowledge)
            else:
                self._investigate(job)
            self.queue.complete(job.job_id, self.owner)
        except Cancelled:
            self._finish(job.investigation_id, "CANCELLED", "Investigation cancelled")
            self.queue.complete(job.job_id, self.owner)
        except Exception as exc:
            log.warning("job %s failed: %s", job.kind, type(exc).__name__, exc_info=True)
            if not self.queue.retry_or_fail(job.job_id, type(exc).__name__):
                METRICS.investigations.labels("FAILED", "none").inc()
        finally:
            done.set()

    def _heartbeat(self, job_id: str, done: threading.Event) -> None:
        while not done.wait(self.queue.lease_us / 3e6):
            try:
                self.queue.renew(job_id, self.owner)
            except Exception:
                log.warning("lease renewal failed")

    def _investigate(self, job: m.Job) -> None:
        inv_id = job.investigation_id
        if inv_id is None:
            raise ValueError("job has no investigation")
        with session_scope(self.engine) as s:
            s.get_one(m.Investigation, inv_id).status = "RUNNING"
        config = {"configurable": {"thread_id": inv_id}, "recursion_limit": RECURSION_LIMIT}
        snapshot = self.graph.get_state(config)
        waiting = any(t.interrupts for t in snapshot.tasks)
        if not snapshot.values:
            self.graph.invoke({"investigation_id": inv_id}, config)
        elif waiting and job.kind == "resume":
            self.graph.invoke(Command(resume=job.payload), config)
        elif snapshot.next and not waiting:
            self.graph.invoke(None, config)  # continue from the last durable checkpoint
        snapshot = self.graph.get_state(config)
        if snapshot.next:
            self._finish(inv_id, "AWAITING_REVIEW", "Draft report is ready for review")
        else:
            self._finish(inv_id, "COMPLETED", "Review recorded")

    def _finish(self, inv_id: str | None, status: str, message: str) -> None:
        if inv_id is None:
            return
        with session_scope(self.engine) as s:
            inv = s.get_one(m.Investigation, inv_id)
            if inv.status == status:
                return
            inv.status = status
            inv.stage = "report_ready" if status == "AWAITING_REVIEW" else status.lower()
            if status != "AWAITING_REVIEW":
                inv.finished_us = now_us()
            add_event(s, inv_id, inv.stage, message)
            METRICS.investigations.labels(status, inv.disposition or "none").inc()
