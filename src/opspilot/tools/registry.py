"""Allowlisted tool execution: validate, bound, cache, audit, persist."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Engine, func, select
from sqlalchemy.exc import OperationalError

from opspilot.catalog import Catalog
from opspilot.knowledge.index import KnowledgeIndex
from opspilot.observability import METRICS
from opspilot.schemas.evidence import EvidenceDraft
from opspilot.storage import models as m
from opspilot.storage.db import now_us, session_scope
from opspilot.telemetry.repository import TelemetryRepository
from opspilot.timeutil import to_us
from opspilot.tools.config import AgentConfig
from opspilot.tools.functions import FUNCTIONS, ToolContext, ToolRejected
from opspilot.tools.ledger import append, digest
from opspilot.tools.scope import InvestigationScope

log = logging.getLogger(__name__)
TOOL_VERSION = "1"
TOOLS = frozenset(FUNCTIONS)


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class ToolResult:
    tool: str
    status: str  # ok | rejected | error | timeout
    evidence_ids: list[str] = field(default_factory=list)
    error: str | None = None
    cached: bool = False


class ToolRegistry:
    def __init__(
        self,
        engine: Engine,
        repo: TelemetryRepository,
        catalog: Catalog,
        index: KnowledgeIndex | None,
        cfg: AgentConfig,
        max_calls: int,
    ) -> None:
        self.engine, self.repo, self.catalog, self.index = engine, repo, catalog, index
        self.cfg, self.max_calls = cfg, max_calls

    def calls_used(self, scope: InvestigationScope) -> int:
        with session_scope(self.engine) as s:
            return (
                s.scalar(
                    select(func.count())
                    .select_from(m.ToolCall)
                    .where(m.ToolCall.investigation_id == scope.investigation_id)
                )
                or 0
            )

    def execute(
        self, scope: InvestigationScope, tool: str, arguments: dict[str, Any], purpose: str
    ) -> ToolResult:
        """Run one tool. Every attempt, including a rejected one, spends budget once."""
        args, error = None, None
        spec = FUNCTIONS.get(tool)
        if spec is None:
            error = "unknown_tool"
        else:
            try:
                args = spec[0].model_validate(arguments)
            except ValidationError:
                error = "invalid_arguments"
        normalised = args.model_dump(mode="json") if args else {"rejected": digest(arguments)}
        key = digest([tool, TOOL_VERSION, normalised, scope.model_dump(mode="json")])
        with session_scope(self.engine) as s:
            done = s.get(m.ToolCall, (scope.investigation_id, key))
        if done is not None:
            METRICS.cache_hits.inc()
            return ToolResult(tool, done.status, list(done.evidence_ids), done.error, cached=True)
        if self.calls_used(scope) >= self.max_calls:
            METRICS.budget_exhausted.labels("tools").inc()
            raise BudgetExceeded("tool call budget exhausted")
        started = time.perf_counter()
        drafts: list[EvidenceDraft] = []
        status = "rejected" if error else "ok"
        if spec and args is not None:
            ctx = ToolContext(self.repo, self.catalog, self.index, self.cfg, scope)
            try:
                drafts = self._bounded(lambda: spec[1](ctx, args))
            except ToolRejected as exc:
                status, error = "rejected", str(exc)
            except FutureTimeout:
                status, error = "timeout", "tool_timeout"
            except Exception as exc:  # type name only: messages may carry hosts or secrets
                log.warning("tool %s failed: %s", tool, type(exc).__name__)
                status, error = "error", type(exc).__name__
        return self._persist(
            scope, tool, key, normalised, purpose, status, error,
            (time.perf_counter() - started) * 1000, drafts,
        )  # fmt: skip

    def _bounded(self, fn: Callable[[], list[EvidenceDraft]]) -> list[EvidenceDraft]:
        """Caller-side timeout with one retry for a transient database error.

        A timed-out read may finish in the background; its result is discarded.
        """
        pool = ThreadPoolExecutor(1)
        try:
            try:
                return pool.submit(fn).result(self.cfg.tool_timeout_seconds)
            except OperationalError:
                return pool.submit(fn).result(self.cfg.tool_timeout_seconds)
        finally:
            pool.shutdown(wait=False)

    def _persist(
        self, scope: InvestigationScope, tool: str, key: str, arguments: dict[str, Any],
        purpose: str, status: str, error: str | None, elapsed: float, drafts: list[EvidenceDraft],
    ) -> ToolResult:  # fmt: skip
        with session_scope(self.engine) as s:
            ids = append(
                s, scope.investigation_id, scope.source_kind, to_us(scope.as_of), tool, drafts
            )
            seq = s.scalar(
                select(func.count())
                .select_from(m.ToolCall)
                .where(m.ToolCall.investigation_id == scope.investigation_id)
            )
            s.add(
                m.ToolCall(
                    investigation_id=scope.investigation_id, request_hash=key, seq=(seq or 0) + 1,
                    tool=tool if tool in TOOLS else "unknown", tool_version=TOOL_VERSION,
                    arguments=arguments, purpose=purpose[:200], status=status,
                    elapsed_ms=round(elapsed, 2), evidence_ids=ids, error=error, created_us=now_us(),
                )
            )  # fmt: skip
        METRICS.tool_calls.labels(tool if tool in TOOLS else "unknown", status).inc()
        return ToolResult(tool, status, ids, error)
