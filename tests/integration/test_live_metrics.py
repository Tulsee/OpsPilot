import json
from collections import defaultdict
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, select

from opspilot.detection.config import load_detection_config
from opspilot.detection.replay import replay_run
from opspilot.detection.rules import RuleDetector
from opspilot.ingestion.live import LiveMonitor
from opspilot.ingestion.prometheus import PrometheusClient, SourceUnavailable
from opspilot.storage import models as m
from opspilot.storage.db import create_db_engine, session_scope
from opspilot.timeutil import from_us, parse_iso, to_us

CFG = load_detection_config("configs/detection.yaml")


class FakePrometheus:
    """Answers raw range-vector queries from recorded samples, as a real server would."""

    def __init__(self, rows):
        self.series, self.down, self.queries = defaultdict(list), False, []
        for r in rows:
            suffix = {"bucket": "_bucket", "count": "_count", "sum": "_sum"}.get(r["statistic"], "")
            labels = {"__name__": r["metric"] + suffix, "service": r["service"], **r["labels"]}
            if r["bucket_le"] is not None:
                labels["le"] = str(r["bucket_le"])
            self.series[json.dumps(labels, sort_keys=True)].append(
                (parse_iso(r["event_time"]).timestamp(), r["value"])
            )

    def __call__(self, request):
        if self.down:
            raise httpx.ConnectError("refused")
        q = dict(httpx.QueryParams(request.content.decode()))
        self.queries.append(q["query"])
        end, width = float(q["time"]), int(q["query"].rsplit("[", 1)[1].rstrip("s]"))
        name, out = q["query"].split("{")[0], []
        for labels, points in self.series.items():
            if json.loads(labels)["__name__"] != name:
                continue
            hit = [[t, str(v)] for t, v in points if end - width < t <= end]
            if hit:
                out.append({"metric": json.loads(labels), "values": hit})
        return httpx.Response(
            200, json={"status": "success", "data": {"resultType": "matrix", "result": out}}
        )


@pytest.fixture
def setup(sessions, engine, catalog):
    def go(scenario):
        s, _, _ = sessions(scenario)
        fake = FakePrometheus(s.metrics)
        client = PrometheusClient(
            "http://prom.test:9090", catalog, transport=httpx.MockTransport(fake)
        )
        times = [parse_iso(r["event_time"]) for r in s.metrics]
        return s, fake, client, LiveMonitor(engine, catalog, CFG, client), min(times), max(times)

    return go


def signals(engine):
    with session_scope(engine) as s:
        return {(a.service, a.signal, a.start_us // 60_000_000) for a in s.scalars(select(m.Alert))}


def drive(monitor, start, end, step=30):
    t = start
    while t <= end + timedelta(seconds=90):
        monitor.poll(t)
        t += timedelta(seconds=step)


@pytest.mark.parametrize("scenario", ["S03", "S00"])
def test_live_and_replay_raise_the_same_alerts(
    setup, engine, catalog, prepared, tmp_path, scenario
):
    _, _, _, monitor, a, b = setup(scenario)
    drive(monitor, a, b)
    import shutil

    s, db, rows = prepared(scenario)
    shutil.copy(db, tmp_path / "replay.db")
    other = create_db_engine(f"sqlite:///{(tmp_path / 'replay.db').as_posix()}")
    replay_run(other, catalog, s.run_id, [RuleDetector(CFG)], CFG, rows)
    assert signals(engine) == signals(other)
    assert bool(signals(engine)) is (scenario == "S03")
    other.dispose()


def test_overlapping_polls_do_not_duplicate_samples(setup, engine):
    _, _, _, monitor, a, _ = setup("S00")
    monitor.poll(a + timedelta(seconds=100))
    n = _count(engine)
    monitor.poll(a + timedelta(seconds=100))
    assert _count(engine) == n > 0


def _count(engine):
    with session_scope(engine) as s:
        return s.scalar(select(func.count()).select_from(m.MetricSample))


def test_outage_is_reported_and_backfilled_without_false_incident(setup, engine):
    _, fake, _, monitor, a, b = setup("S00")
    drive(monitor, a, a + timedelta(seconds=150))
    fake.down = True
    state = monitor.poll(a + timedelta(seconds=300))
    assert state.available is False
    assert signals(engine) == set()
    fake.down = False
    drive(monitor, a + timedelta(seconds=420), b)
    assert signals(engine) == set()
    with session_scope(engine) as s:  # backfilled samples record their true, later arrival
        late = s.scalar(select(func.max(m.MetricSample.observed_us - m.MetricSample.event_us)))
    assert late > 120_000_000


def test_restart_continues_the_same_run(setup, engine, catalog):
    _, _, client, monitor, a, b = setup("S03")
    middle = a + (b - a) / 2
    drive(monitor, a, middle)
    again = LiveMonitor(engine, catalog, CFG, client)
    drive(again, middle + timedelta(seconds=100), b)
    with session_scope(engine) as s:
        assert s.scalar(select(func.count()).select_from(m.IngestionRun)) == 1
        assert s.scalar(select(func.count()).select_from(m.Incident)) == 1


def test_only_allowlisted_metrics_and_services_are_requested(setup, catalog, engine):
    _, fake, client, monitor, a, _ = setup("S00")
    fake.series[json.dumps({"__name__": "http_requests_total", "service": "billing"})].append(
        (a.timestamp(), 1)
    )
    fake.series[json.dumps({"__name__": "secret_metric", "service": "orders"})].append(
        (a.timestamp(), 1)
    )
    monitor.poll(a + timedelta(seconds=30))
    assert all('service=~"gateway|orders|payments"' in q for q in fake.queries)
    with session_scope(engine) as s:
        assert set(s.scalars(select(m.MetricSample.service).distinct())) <= set(catalog.ids)


@pytest.mark.parametrize(
    "reply", [httpx.Response(500), httpx.Response(200, text="<html>"), httpx.Response(200, json={"status": "error"}),
              httpx.Response(302, headers={"location": "http://evil.example"})]
)  # fmt: skip
def test_bad_answers_mean_unavailable_not_zero(catalog, reply):
    c = PrometheusClient("http://p", catalog, transport=httpx.MockTransport(lambda r: reply))
    with pytest.raises(SourceUnavailable):
        c.samples(from_us(to_us(parse_iso("2026-12-01T00:00:00Z"))), 60)


def test_url_must_be_plain_http(catalog):
    for url in ("file:///etc/passwd", "http://user:pw@host", "ftp://x"):
        with pytest.raises(ValueError):
            PrometheusClient(url, catalog)


def _silence(fake, start, end):
    for key, points in fake.series.items():
        fake.series[key] = [p for p in points if not start.timestamp() < p[0] < end.timestamp()]


def test_time_when_nothing_was_watching_is_not_a_telemetry_failure(setup, engine):
    """Laptop asleep: neither OpsPilot nor Prometheus recorded anything."""
    _, fake, _, monitor, a, b = setup("S00")
    asleep, awake = a + timedelta(seconds=150), a + timedelta(seconds=480)
    _silence(fake, asleep, awake)
    drive(monitor, a, asleep - timedelta(seconds=90))
    drive(monitor, awake + timedelta(seconds=30), b)
    assert signals(engine) == set()


def test_silence_while_watching_is_a_telemetry_failure(setup, engine):
    _, fake, _, monitor, a, b = setup("S00")
    _silence(fake, a + timedelta(seconds=150), a + timedelta(seconds=480))
    drive(monitor, a, b)
    assert {x[1] for x in signals(engine)} == {"telemetry_missing"}
