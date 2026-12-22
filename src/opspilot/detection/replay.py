"""Event-time replay: features -> detectors -> persistent alerts -> incidents."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Sequence
from datetime import datetime, timedelta

from sqlalchemy import Engine, insert

from opspilot.catalog import Catalog
from opspilot.detection.config import DetectionConfig
from opspilot.detection.features import FEATURE_VERSION, FeatureRow, compute_window
from opspilot.detection.rules import Detector, Finding
from opspilot.incidents.manager import IncidentManager
from opspilot.storage import models as m
from opspilot.storage.db import session_scope
from opspilot.telemetry.repository import TelemetryRepository
from opspilot.timeutil import to_us


def iter_windows(
    start: datetime, end: datetime, seconds: int
) -> Iterator[tuple[datetime, datetime]]:
    t = start.replace(second=0, microsecond=0)
    step = timedelta(seconds=seconds)
    if t < start - timedelta(seconds=2):
        t += step
    while t + step <= end:
        yield t, t + step
        t += step


def build_features(
    repo: TelemetryRepository, catalog: Catalog, run_id: str, window_seconds: int = 60
) -> list[FeatureRow]:
    bounds = repo.run_bounds(run_id)
    if bounds is None:
        raise ValueError(f"run {run_id} has not been ingested")
    out: list[FeatureRow] = []
    history: dict[str, list[FeatureRow]] = defaultdict(list)
    for a, b in iter_windows(*bounds, window_seconds):
        for service in catalog.ids:
            row = compute_window(repo, catalog, run_id, service, a, b, history=history[service])
            history[service].append(row)
            out.append(row)
    return out


def store_features(engine: Engine, rows: Sequence[FeatureRow]) -> None:
    if not rows:
        return
    with session_scope(engine) as s:
        s.connection().execute(
            insert(m.FeatureWindow.__table__).prefix_with("OR IGNORE"),  # type: ignore[arg-type]
            [
                {
                    "run_id": r.run_id, "service": r.service, "start_us": to_us(r.start),
                    "end_us": to_us(r.end), "feature_version": FEATURE_VERSION,
                    "features": r.features, "coverage": r.get("coverage") or 0.0,
                }
                for r in rows
            ],
        )  # fmt: skip


class PersistenceFilter:
    """Turns per-window findings into alerts only after N consecutive abnormal windows."""

    def __init__(self, cfg: DetectionConfig) -> None:
        self.cfg = cfg
        self.pending: dict[tuple[str, str], list[Finding]] = {}

    def step(self, service: str, findings: Sequence[Finding]) -> list[tuple[Finding, datetime]]:
        """Return (finding, episode start) pairs that are now persistent."""
        current = {(service, f.signal): f for f in findings}
        for key in [k for k in self.pending if k[0] == service and k not in current]:
            del self.pending[key]
        out = []
        for key, f in current.items():
            episode = self.pending.setdefault(key, [])
            episode.append(f)
            if len(episode) >= self.cfg.persistence_windows:
                out.append((f, episode[0].row.start))
        return out


def replay_run(
    engine: Engine,
    catalog: Catalog,
    run_id: str,
    detectors: Sequence[Detector],
    cfg: DetectionConfig,
    rows: Sequence[FeatureRow] | None = None,
) -> list[str]:
    """Replay a recorded session in event-time order. Safe to repeat."""
    rows = rows or build_features(TelemetryRepository(engine), catalog, run_id, cfg.window_seconds)
    store_features(engine, rows)
    manager = IncidentManager(engine, catalog, cfg)
    persistence = PersistenceFilter(cfg)
    touched: list[str] = []
    windows: dict[datetime, list[FeatureRow]] = defaultdict(list)
    for r in rows:
        windows[r.start].append(r)
    for start in sorted(windows):
        abnormal: set[str] = set()
        for row in windows[start]:
            findings = [f for d in detectors for f in d.detect(row)]
            if findings:
                abnormal.add(row.service)
            for finding, episode in persistence.step(row.service, findings):
                incident = manager.record(catalog.environment, finding, episode)
                if incident not in touched:
                    touched.append(incident)
        manager.observe_window(run_id, windows[start][0].end, abnormal)
    return touched
