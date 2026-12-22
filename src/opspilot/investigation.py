"""Creation and progress records for bounded investigations."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from opspilot.catalog import Catalog
from opspilot.storage import models as m
from opspilot.storage.db import audit, now_us, session_scope
from opspilot.timeutil import from_us, to_us
from opspilot.tools.config import AgentConfig

Mode = Literal["playbook", "agentic"]
MIN_WINDOW_US = 60 * 1_000_000


class InvalidCutoff(ValueError):
    pass


def default_cutoff(engine: Engine, incident_id: str) -> datetime:
    """Latest sensible cutoff: the end of the incident as recorded, plus allowed lateness."""
    with session_scope(engine) as s:
        inc = s.get_one(m.Incident, incident_id)
        run = s.get_one(m.IngestionRun, inc.run_id)
        return from_us(min(inc.last_seen_us + 15_000_000, run.end_us or inc.last_seen_us))


def add_investigation(
    s: Session, incident_id: str, as_of: datetime, mode: str, cfg: AgentConfig, actor: str,
    parent_id: str | None = None, config: dict[str, Any] | None = None,
) -> str:  # fmt: skip
    inc = s.get(m.Incident, incident_id)
    if inc is None:
        raise KeyError(incident_id)
    run = s.get_one(m.IngestionRun, inc.run_id)
    cutoff = to_us(as_of)
    if not inc.start_us + MIN_WINDOW_US <= cutoff <= (run.end_us or 0):
        raise InvalidCutoff("cutoff must fall inside the recorded incident interval")
    investigation_id = f"inv-{uuid.uuid4().hex[:12]}"
    s.add(
        m.Investigation(
            investigation_id=investigation_id, incident_id=incident_id, parent_id=parent_id,
            mode=mode, as_of_us=cutoff, scope={}, status="QUEUED", stage="queued", warnings=[],
            config={"agent": cfg.version, "prompt": cfg.prompt_version, **(config or {})},
            created_us=now_us(),
        )
    )  # fmt: skip
    s.flush()
    add_event(s, investigation_id, "queued", f"Investigation queued by {actor}")
    audit(s, actor, investigation_id, "investigation.create", mode=mode)
    return investigation_id


def create_investigation(
    engine: Engine, catalog: Catalog, incident_id: str, as_of: datetime, mode: str,
    cfg: AgentConfig, actor: str,
) -> str:  # fmt: skip
    with session_scope(engine) as s:
        return add_investigation(s, incident_id, as_of, mode, cfg, actor)


def add_event(s: Session, investigation_id: str, stage: str, message: str) -> None:
    seq = s.scalar(
        select(func.max(m.InvestigationEvent.seq)).where(
            m.InvestigationEvent.investigation_id == investigation_id
        )
    )
    s.add(
        m.InvestigationEvent(
            investigation_id=investigation_id, seq=(seq or 0) + 1, at_us=now_us(), stage=stage,
            message=message[:500],
        )
    )  # fmt: skip
    s.flush()
