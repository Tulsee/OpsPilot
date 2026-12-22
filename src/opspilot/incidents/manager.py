"""Groups alerts by family, topology and time; keeps an auditable, versioned lifecycle."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, delete, func, select, update
from sqlalchemy.orm import Session

from opspilot.catalog import Catalog
from opspilot.detection.config import DetectionConfig
from opspilot.detection.rules import Finding
from opspilot.ingestion.sanitize import redact
from opspilot.observability import METRICS
from opspilot.storage import models as m
from opspilot.storage.db import audit, now_us, session_scope
from opspilot.timeutil import to_us

ACTIVE = ("OPEN", "ACKNOWLEDGED", "REOPENED")
SYMPTOM = {
    "high_error_rate": "elevated error rate",
    "high_latency": "elevated latency",
    "dependency_slow": "slow dependency calls",
    "dependency_errors": "failing dependency calls",
    "pool_wait_high": "elevated pool wait",
    "telemetry_missing": "missing telemetry",
    "multivariate_anomaly": "unusual combination of metrics",
}
_SEVERITY = {"low": 0, "medium": 1, "high": 2}


# numbers are assigned as max + 1, so creation is serialised between API and monitoring threads
_CREATE = threading.Lock()


class ConflictError(RuntimeError):
    """The record changed since the caller read it."""


class IncidentManager:
    def __init__(self, engine: Engine, catalog: Catalog, cfg: DetectionConfig) -> None:
        self.engine, self.catalog, self.cfg = engine, catalog, cfg

    # -- detector path ------------------------------------------------------

    def record(self, environment: str, f: Finding, episode_start: datetime) -> str:
        """Insert or extend the alert and attach it to exactly one incident."""
        row = f.row
        fingerprint = _digest(environment, row.service, f.signal, f.detector_version, row.run_id)
        alert_id = "al-" + _digest(fingerprint, str(to_us(episode_start)))[:20]
        with _CREATE, session_scope(self.engine) as s:
            alert = s.get(m.Alert, alert_id)
            if alert is None:
                alert = m.Alert(
                    alert_id=alert_id, run_id=row.run_id, environment=environment,
                    service=row.service, signal=f.signal, detector_version=f.detector_version,
                    start_us=to_us(episode_start), end_us=to_us(row.end), severity=f.severity,
                    metric=f.metric, score=f.score, threshold=f.threshold, fingerprint=fingerprint,
                    evidence_ref={"feature_window": row.start.isoformat(), "value": f.value},
                )  # fmt: skip
                s.add(alert)
                s.flush()
                METRICS.alerts.labels(f.signal, f.severity).inc()
                incident = self._incident_for(s, environment, f, alert)
                s.add(m.IncidentAlert(incident_id=incident.incident_id, alert_id=alert_id))
                s.flush()
                self._refresh(s, incident)
                return incident.incident_id
            incident_id = s.scalar(
                select(m.IncidentAlert.incident_id).where(m.IncidentAlert.alert_id == alert_id)
            )
            incident = s.get_one(m.Incident, incident_id)
            if to_us(row.end) > alert.end_us:  # same episode continues
                alert.end_us = to_us(row.end)
                if (f.score or 0) > (alert.score or 0):
                    alert.score, alert.severity = f.score, f.severity
                    alert.evidence_ref = {
                        "feature_window": row.start.isoformat(),
                        "value": f.value,
                    }
                s.flush()
                self._refresh(s, incident)
            return incident.incident_id

    def _incident_for(self, s: Session, environment: str, f: Finding, alert: m.Alert) -> m.Incident:
        gap = self.cfg.correlation_gap_seconds * 1_000_000
        reopen = self.cfg.reopen_gap_seconds * 1_000_000
        related = {alert.service, *self.catalog.neighbours(alert.service)}
        candidates = s.scalars(
            select(m.Incident)
            .where(m.Incident.environment == environment, m.Incident.run_id == alert.run_id)
            .order_by(m.Incident.last_seen_us.desc())
        )
        for inc in candidates:
            if self._family(s, inc) != f.family or inc.last_seen_us > alert.end_us + gap:
                continue
            distance = alert.start_us - inc.last_seen_us
            same_service = alert.service in inc.services
            if inc.status in ACTIVE and distance <= gap and related & set(inc.services):
                inc.version += 1
                _event(s, inc, "detector", "alert_added", signal=f.signal, service=alert.service)
                return inc
            if inc.status == "RESOLVED" and same_service and distance <= reopen:
                inc.version += 1
                _event(s, inc, "detector", "alert_added", signal=f.signal, service=alert.service)
                inc.status, inc.recovered_us = "REOPENED", None
                _event(s, inc, "detector", "reopened")
                return inc
        title = f"{alert.service}: {SYMPTOM.get(f.signal, f.signal)}"
        inc = self._new(s, environment, alert.run_id, title, [alert.service], alert.start_us,
                        alert.end_us, f.severity, "detector")  # fmt: skip
        _event(s, inc, "detector", "opened", signal=f.signal, service=alert.service)
        return inc

    @staticmethod
    def _family(s: Session, inc: m.Incident) -> str:
        if inc.origin == "manual":
            return "manual"
        signals = _alerts(s, inc.incident_id)
        return "quality" if all(a.signal == "telemetry_missing" for a in signals) else "application"

    @staticmethod
    def _new(
        s: Session, environment: str, run_id: str, title: str, services: list[str],
        start_us: int, last_us: int, severity: str, origin: str,
    ) -> m.Incident:  # fmt: skip
        number = (s.scalar(select(func.max(m.Incident.number))) or 0) + 1
        inc = m.Incident(
            incident_id=f"INC-{number:04d}", number=number, environment=environment,
            run_id=run_id, title=title, services=services, start_us=start_us, last_seen_us=last_us,
            status="OPEN", severity=severity, origin=origin, impact={}, version=1,
            created_us=now_us(),
        )  # fmt: skip
        s.add(inc)
        s.flush()
        return inc

    def _refresh(self, s: Session, inc: m.Incident) -> None:
        alerts = _alerts(s, inc.incident_id)
        inc.services = sorted(
            {a.service for a in alerts} | set(inc.services), key=self.catalog.downstream_depth
        )
        inc.start_us = min([a.start_us for a in alerts] + [inc.start_us])
        inc.last_seen_us = max([a.end_us for a in alerts] + [inc.last_seen_us])
        inc.severity = max((a.severity for a in alerts), key=_SEVERITY.__getitem__)
        inc.impact = self._impact(s, inc)

    def _impact(self, s: Session, inc: m.Incident) -> dict[str, Any]:
        """Measured counts at the most upstream affected service. No user or revenue estimates."""
        entry = min(inc.services, key=self.catalog.downstream_depth)
        rows = s.scalars(
            select(m.FeatureWindow).where(
                m.FeatureWindow.run_id == inc.run_id, m.FeatureWindow.service == entry,
                m.FeatureWindow.start_us >= inc.start_us, m.FeatureWindow.end_us <= inc.last_seen_us,
            )
        ).all()  # fmt: skip
        known = [r.features for r in rows if r.features.get("request_count") is not None]
        p95 = [f["p95_ms"] for f in known if f.get("p95_ms") is not None]
        return {
            "measured_at_service": entry,
            "request_count": round(sum(f["request_count"] for f in known)),
            "error_count": round(sum(f["request_count"] * (f["error_rate"] or 0) for f in known)),
            "peak_p95_ms": max(p95, default=None),
            "duration_seconds": round((inc.last_seen_us - inc.start_us) / 1e6),
            "windows_with_data": len(known),
            "windows_expected": len(rows),
        }

    def observe_window(self, run_id: str, window_end: datetime, abnormal: set[str]) -> None:
        """Resolve incidents once every affected service has been healthy long enough."""
        need = self.cfg.recovery_windows * self.cfg.window_seconds * 1_000_000
        end = to_us(window_end)
        with session_scope(self.engine) as s:
            for inc in s.scalars(
                select(m.Incident).where(
                    m.Incident.run_id == run_id, m.Incident.status.in_(ACTIVE),
                    m.Incident.origin == "detector",
                )
            ):  # fmt: skip
                if not abnormal & set(inc.services) and end - inc.last_seen_us >= need:
                    inc.status, inc.recovered_us = "RESOLVED", end
                    inc.version += 1
                    _event(
                        s, inc, "detector", "recovered", healthy_windows=self.cfg.recovery_windows
                    )

    # -- operator path ------------------------------------------------------

    def create_manual(
        self, environment: str, run_id: str, services: Sequence[str], start: datetime,
        end: datetime, title: str, actor: str,
    ) -> str:  # fmt: skip
        if not services or set(services) - set(self.catalog.ids):
            raise ValueError("unknown service")
        a, b = to_us(start), to_us(end)
        with _CREATE, session_scope(self.engine) as s:
            run = s.get(m.IngestionRun, run_id)
            if run is None or run.environment != environment:
                raise ValueError("unknown run")
            if not a < b or a < (run.start_us or 0) or b > (run.end_us or 0):
                raise ValueError("interval must lie inside the recorded data")
            inc = self._new(s, environment, run_id, title, list(services), a, b, "medium", "manual")
            inc.impact = self._impact(s, inc)
            _event(s, inc, actor, "opened", origin="manual")
            audit(s, actor, inc.incident_id, "incident.create")
            return inc.incident_id

    def acknowledge(self, incident_id: str, actor: str, version: int) -> None:
        with session_scope(self.engine) as s:
            inc = self._locked(s, incident_id, version, {"OPEN", "REOPENED"})
            inc.status = "ACKNOWLEDGED"
            _event(s, inc, actor, "acknowledged")
            audit(s, actor, incident_id, "incident.acknowledge")

    def resolve(self, incident_id: str, actor: str, version: int, note: str) -> None:
        with session_scope(self.engine) as s:
            inc = self._locked(s, incident_id, version, set(ACTIVE))
            inc.status = "RESOLVED"
            _event(s, inc, actor, "resolved", note=note)
            audit(s, actor, incident_id, "incident.resolve")

    def split(self, incident_id: str, actor: str, version: int, alert_ids: Sequence[str]) -> str:
        """Move some alerts into a new incident. The detector keeps following each alert."""
        with _CREATE, session_scope(self.engine) as s:
            inc = self._locked(s, incident_id, version, set(ACTIVE) | {"RESOLVED"})
            alerts = _alerts(s, incident_id)
            chosen = [a for a in alerts if a.alert_id in set(alert_ids)]
            if len(chosen) != len(set(alert_ids)) or not 0 < len(chosen) < len(alerts):
                raise ValueError("choose at least one, but not all, of this incident's alerts")
            first = min(chosen, key=lambda a: (a.start_us, a.service))
            title = f"{first.service}: {SYMPTOM.get(first.signal, first.signal)}"
            new = self._new(
                s, inc.environment, inc.run_id, title, [first.service], first.start_us,
                first.end_us, first.severity, "detector",
            )  # fmt: skip
            new.status, new.recovered_us = inc.status, inc.recovered_us
            s.execute(
                update(m.IncidentAlert)
                .where(m.IncidentAlert.alert_id.in_([a.alert_id for a in chosen]))
                .values(incident_id=new.incident_id)
            )
            for x in (inc, new):
                mine = _alerts(s, x.incident_id)
                x.services = []
                x.start_us, x.last_seen_us = mine[0].start_us, mine[0].end_us
                self._refresh(s, x)
            _event(s, new, actor, "opened", split_from=incident_id)
            _event(s, inc, actor, "split", into=new.incident_id, alerts=len(chosen))
            audit(s, actor, incident_id, "incident.split", into=new.incident_id)
            return new.incident_id

    def merge(
        self, incident_id: str, actor: str, version: int, other_id: str, other_version: int
    ) -> None:
        """Absorb another incident of the same recording. Its own history stays readable."""
        if incident_id == other_id:
            raise ValueError("choose a different incident")
        with session_scope(self.engine) as s:
            allowed = set(ACTIVE) | {"RESOLVED"}
            inc = self._locked(s, incident_id, version, allowed)
            other = self._locked(s, other_id, other_version, allowed)
            if (inc.environment, inc.run_id) != (other.environment, other.run_id):
                raise ValueError("only incidents of the same recording can be merged")
            running = select(func.count()).select_from(m.Investigation).where(
                m.Investigation.incident_id == other_id,
                m.Investigation.status.in_(("QUEUED", "RUNNING")),
            )  # fmt: skip
            if s.scalar(running):
                raise ConflictError("the other incident is being investigated")
            moved = [a.alert_id for a in _alerts(s, other_id)]
            s.execute(delete(m.IncidentAlert).where(m.IncidentAlert.incident_id == other_id))
            s.add_all(m.IncidentAlert(incident_id=incident_id, alert_id=i) for i in moved)
            s.flush()
            inc.services = sorted(
                {*inc.services, *other.services}, key=self.catalog.downstream_depth
            )
            inc.start_us = min(inc.start_us, other.start_us)
            inc.last_seen_us = max(inc.last_seen_us, other.last_seen_us)
            inc.severity = max(inc.severity, other.severity, key=_SEVERITY.__getitem__)
            inc.impact = self._impact(s, inc)
            if other.status in ACTIVE and inc.status == "RESOLVED":
                inc.status, inc.recovered_us = "REOPENED", None
            other.status = "MERGED"
            _event(s, inc, actor, "merged", absorbed=other_id, alerts=len(moved))
            _event(s, other, actor, "merged", into=incident_id)
            audit(s, actor, incident_id, "incident.merge", absorbed=other_id)

    def confirm_cause(
        self, incident_id: str, actor: str, version: int, cause_id: str, service: str, basis: str
    ) -> None:
        """Record what an engineer established independently. Reports are never rewritten."""
        if service not in self.catalog.ids or not basis.strip():
            raise ValueError("a known service and the basis of the confirmation are required")
        with session_scope(self.engine) as s:
            inc = self._locked(s, incident_id, version, set(ACTIVE) | {"RESOLVED"})
            _event(
                s, inc, actor, "cause_confirmed", cause_id=cause_id, service=service,
                basis=redact(basis)[:2000],
            )  # fmt: skip
            audit(s, actor, incident_id, "incident.confirm_cause", cause_id=cause_id)

    @staticmethod
    def _locked(s: Session, incident_id: str, version: int, allowed: set[str]) -> m.Incident:
        inc = s.get(m.Incident, incident_id)
        if inc is None:
            raise KeyError(incident_id)
        if inc.version != version:
            raise ConflictError("incident was modified; reload and retry")
        if inc.status not in allowed:
            raise ConflictError(f"not allowed while {inc.status}")
        inc.version += 1
        return inc

    # -- reads --------------------------------------------------------------

    def get(self, incident_id: str) -> m.Incident:
        with session_scope(self.engine) as s:
            return s.get_one(m.Incident, incident_id)

    def events(self, incident_id: str) -> list[m.IncidentEvent]:
        with session_scope(self.engine) as s:
            return list(
                s.scalars(
                    select(m.IncidentEvent)
                    .where(m.IncidentEvent.incident_id == incident_id)
                    .order_by(m.IncidentEvent.id)
                )
            )


def _digest(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _alerts(s: Session, incident_id: str) -> list[m.Alert]:
    return list(
        s.scalars(
            select(m.Alert)
            .join(m.IncidentAlert, m.IncidentAlert.alert_id == m.Alert.alert_id)
            .where(m.IncidentAlert.incident_id == incident_id)
        )
    )


def _event(s: Session, inc: m.Incident, actor: str, kind: str, **detail: Any) -> None:
    s.add(
        m.IncidentEvent(
            incident_id=inc.incident_id, at_us=now_us(), actor=actor, kind=kind, detail=detail
        )
    )
    s.flush()
