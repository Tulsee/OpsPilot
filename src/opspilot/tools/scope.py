"""Server-side investigation scope. The model never supplies or widens it."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import Engine, select

from opspilot.catalog import Catalog
from opspilot.schemas.common import StrictModel, UtcDatetime
from opspilot.storage import models as m
from opspilot.storage.db import session_scope
from opspilot.telemetry.repository import TelemetryScope
from opspilot.timeutil import from_us, to_us
from opspilot.tools.config import AgentConfig

ALERT_DELAY = timedelta(seconds=120 + 15)  # two persistent windows plus allowed lateness
NEXT_WINDOW = timedelta(seconds=60 + 15)  # when the window after the last abnormal one is known


class InvestigationScope(StrictModel):
    investigation_id: str
    incident_id: str
    run_id: str
    environment: str
    source_kind: str
    affected: list[str]
    primary: str
    services: list[str]
    window_start: UtcDatetime
    window_end: UtcDatetime
    baseline_start: UtcDatetime
    baseline_end: UtcDatetime
    as_of: UtcDatetime
    topology_version: str
    index_version: str | None

    @property
    def telemetry(self) -> TelemetryScope:
        return TelemetryScope(run_id=self.run_id, environment=self.environment, as_of=self.as_of)


def visible_alerts(engine: Engine, incident_id: str, as_of_us: int) -> list[m.Alert]:
    """Alerts that had already been raised at the cutoff."""
    with session_scope(engine) as s:
        alerts = s.scalars(
            select(m.Alert)
            .join(m.IncidentAlert, m.IncidentAlert.alert_id == m.Alert.alert_id)
            .where(m.IncidentAlert.incident_id == incident_id)
            .order_by(m.Alert.start_us, m.Alert.service, m.Alert.signal)
        ).all()
    delay = int(ALERT_DELAY.total_seconds() * 1_000_000)
    return [a for a in alerts if a.start_us + delay <= as_of_us]


def build_scope(
    engine: Engine, catalog: Catalog, investigation_id: str, cfg: AgentConfig
) -> InvestigationScope:
    with session_scope(engine) as s:
        inv = s.get_one(m.Investigation, investigation_id)
        inc = s.get_one(m.Incident, inv.incident_id)
        run = s.get_one(m.IngestionRun, inc.run_id)
        index = s.scalar(select(m.IndexVersion.version).where(m.IndexVersion.active))
    alerts = visible_alerts(engine, inc.incident_id, inv.as_of_us)
    named = {a.service for a in alerts} if inc.origin == "detector" and alerts else inc.services
    affected = sorted(set(named) & set(catalog.ids), key=catalog.downstream_depth)
    if not affected:
        raise ValueError("incident has no monitored service in scope")
    allowed = set(affected).union(*(catalog.neighbours(x) for x in affected))
    as_of = from_us(inv.as_of_us)
    start = from_us(inc.start_us)
    end = min(from_us(inc.last_seen_us) if inc.origin == "manual" else as_of, as_of)
    last_seen = from_us(inc.last_seen_us)
    if inc.origin == "detector" and last_seen + NEXT_WINDOW <= as_of:
        end = min(end, last_seen)  # by the cutoff, a later healthy window had already closed
    if end - start < timedelta(seconds=60):
        end = min(as_of, start + timedelta(seconds=60))
    if to_us(end) <= to_us(start):
        raise ValueError("the cutoff precedes the incident")
    floor = from_us(run.start_us or inc.start_us)
    baseline_end = start - timedelta(seconds=15)
    baseline_start = max(floor, baseline_end - timedelta(seconds=cfg.baseline_seconds))
    return InvestigationScope(
        investigation_id=investigation_id, incident_id=inc.incident_id, run_id=inc.run_id,
        environment=inc.environment, source_kind=run.source_kind, affected=affected,
        primary=affected[-1], services=sorted(allowed, key=catalog.downstream_depth),
        window_start=start, window_end=end, baseline_start=min(baseline_start, baseline_end),
        baseline_end=baseline_end, as_of=as_of, topology_version=catalog.topology_version,
        index_version=index,
    )  # fmt: skip
