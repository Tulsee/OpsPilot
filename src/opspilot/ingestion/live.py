"""Polls a live metric source into a daily run and detects over completed windows only."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine

from opspilot.catalog import Catalog
from opspilot.detection.config import DetectionConfig
from opspilot.detection.features import FeatureRow, compute_window
from opspilot.detection.replay import StreamingDetector, store_features
from opspilot.detection.rules import RuleDetector
from opspilot.ingestion.pipeline import (
    LATENESS_SECONDS,
    BadRecord,
    RunScope,
    normalise,
    store_rows,
    sync_catalog,
)
from opspilot.ingestion.prometheus import PrometheusClient, SourceUnavailable
from opspilot.observability import METRICS
from opspilot.storage import models as m
from opspilot.storage.db import now_us, session_scope
from opspilot.telemetry.repository import TelemetryRepository
from opspilot.timeutil import from_us, iso, to_us

log = logging.getLogger(__name__)
FIRST_LOOKBACK = 60
MAX_LOOKBACK = 3600
OVERLAP = 30


@dataclass(frozen=True)
class PollState:
    available: bool
    inserted: int = 0
    windows: int = 0


class LiveMonitor:
    def __init__(
        self, engine: Engine, catalog: Catalog, cfg: DetectionConfig, client: PrometheusClient
    ) -> None:
        self.engine, self.catalog, self.cfg, self.client = engine, catalog, cfg, client
        self.repo = TelemetryRepository(engine)
        self.run_id = ""
        self.detector = StreamingDetector(engine, catalog, "", [RuleDetector(cfg)], cfg)
        self.state = PollState(False)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- one poll -----------------------------------------------------------

    def poll(self, now: datetime | None = None) -> PollState:
        now = now or datetime.now(UTC)
        since = self._open_run(now)
        width = FIRST_LOOKBACK if since is None else (now - since).total_seconds() + OVERLAP
        try:
            raw = self.client.samples(now, int(min(MAX_LOOKBACK, max(OVERLAP, width))))
        except SourceUnavailable as exc:
            # No rows and no detection: an unreachable source says nothing about service health.
            log.warning("metric source unavailable: %s", exc)
            METRICS.source_up.set(0)
            self.state = PollState(False)
            return self.state
        METRICS.source_up.set(1)
        inserted = self._store(raw, now)
        self.state = PollState(True, inserted, self._detect(now, since))
        return self.state

    def _open_run(self, now: datetime) -> datetime | None:
        """Use one run per UTC day. Returns the time of the last successful poll."""
        run_id = f"live-{self.catalog.environment}-{now:%Y%m%d}"
        with session_scope(self.engine) as s:
            run = s.get(m.IngestionRun, run_id)
            if run is None:
                sync_catalog(s, self.catalog)
                run = m.IngestionRun(
                    run_id=run_id, environment=self.catalog.environment,
                    source_kind="live_prometheus", manifest_sha256="live", status="running",
                    cursor={}, counts={}, created_us=now_us(),
                )  # fmt: skip
                s.add(run)
            polled, detected = run.cursor.get("polled_us"), run.cursor.get("detected_us")
        if run_id != self.run_id:
            self.run_id = run_id
            self.detector = StreamingDetector(
                self.engine, self.catalog, run_id, [RuleDetector(self.cfg)], self.cfg
            )
            if detected:
                self._prime(from_us(detected), now)
        return from_us(polled) if polled else None

    def _prime(self, detected: datetime, now: datetime) -> None:
        """After a restart, rebuild baselines and pending episodes from stored samples."""
        bounds = self.repo.run_bounds(self.run_id)
        if bounds is None:
            return
        step = timedelta(seconds=self.cfg.window_seconds)
        start = max(bounds[0].replace(second=0, microsecond=0), detected - 10 * step)
        while start + step <= detected:
            self.detector.step(self._window(start, start + step, now), record=False)
            start += step

    def _store(self, raw: list[dict[str, object]], now: datetime) -> int:
        manifest = RunScope(self.run_id, self.catalog.environment)
        rows, rejected = [], 0
        for r in raw:
            t = float(str(r["time"]))
            if datetime.fromtimestamp(t, UTC).strftime("%Y%m%d") != self.run_id[-8:]:
                continue  # belongs to yesterday's run
            record = {k: v for k, v in r.items() if k != "time"}
            record |= {
                "run_id": self.run_id, "environment": self.catalog.environment,
                "source_kind": "live_prometheus", "event_time": iso(datetime.fromtimestamp(t, UTC)),
                "observed_at": iso(now),
            }  # fmt: skip
            try:
                rows.append(normalise("metrics", record, manifest, self.catalog, None))
            except BadRecord:
                rejected += 1
        METRICS.rejected.inc(rejected)
        inserted = 0
        with session_scope(self.engine) as s:
            for i in range(0, len(rows), 2000):
                inserted += store_rows(s, "metrics", rows[i : i + 2000])
            run = s.get_one(m.IngestionRun, self.run_id)
            if rows and run.start_us is None:
                run.start_us = min(r["event_us"] for r in rows)
            run.end_us = to_us(now)
            run.watermark_us = to_us(now) - LATENESS_SECONDS * 1_000_000
            run.cursor = {**run.cursor, "polled_us": to_us(now)}
            run.counts = {
                "metrics": run.counts.get("metrics", 0) + inserted,
                "rejected": run.counts.get("rejected", 0) + rejected,
            }
        METRICS.records.inc(inserted)
        if raw:
            METRICS.source_lag.set(now.timestamp() - max(float(str(r["time"])) for r in raw))
        return inserted

    def _window(self, start: datetime, end: datetime, now: datetime) -> list[FeatureRow]:
        return [
            compute_window(
                self.repo, self.catalog, self.run_id, service, start, end, as_of=now,
                history=self.detector.history[service],
            )
            for service in self.catalog.ids
        ]  # fmt: skip

    def _detect(self, now: datetime, polled: datetime | None) -> int:
        step = timedelta(seconds=self.cfg.window_seconds)
        with session_scope(self.engine) as s:
            run = s.get_one(m.IngestionRun, self.run_id)
            done, first = run.cursor.get("detected_us"), run.start_us
        if first is None:
            return 0
        if done:
            start = from_us(done)
        else:
            start = from_us(first).replace(second=0, microsecond=0)
            if start < from_us(first) - timedelta(seconds=2):
                start += step
        count = 0
        while start + step + timedelta(seconds=LATENESS_SECONDS) <= now:
            rows = self._window(start, start + step, now)
            unwatched = polled is not None and start + step > polled and now - polled > step
            if unwatched and not any(r.get("coverage") for r in rows):
                pass  # nobody was recording (computer asleep, both programs stopped): unknown
            else:
                store_features(self.engine, rows)
                self.detector.step(rows)
            start += step
            count += 1
            with session_scope(self.engine) as s:
                run = s.get_one(m.IngestionRun, self.run_id)
                run.cursor = {**run.cursor, "detected_us": to_us(start)}
        METRICS.windows.inc(count)
        return count

    # -- background loop ----------------------------------------------------

    def start(self, interval: float = 15) -> None:
        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.poll()
                except Exception:
                    log.exception("live poll failed")
                self._stop.wait(interval)

        self._thread = threading.Thread(target=loop, name="opspilot-live", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(10)
        self.client.close()
