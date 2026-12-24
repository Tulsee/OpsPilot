from datetime import timedelta

import pytest
from sqlalchemy import insert

from opspilot.ingestion.pipeline import ingest_manifest
from opspilot.storage import models as m
from opspilot.telemetry.repository import Signal, TelemetryRepository, TelemetryScope
from opspilot.timeutil import parse_iso, to_us

T0 = parse_iso("2026-12-01T10:00:00Z")


def at(sec):
    return T0 + timedelta(seconds=sec)


def scope(as_of=10_000, run="r1", env="local-demo"):
    return TelemetryScope(run_id=run, environment=env, as_of=at(as_of))


def add(engine, rows):
    base = {
        "run_id": "r1", "environment": "local-demo", "service": "orders", "source_kind": "synthetic_lab",
        "unit": "requests", "statistic": "counter", "metric": "http_requests_total",
        "labels": {"status": "200"}, "bucket_le": None,
    }  # fmt: skip
    out = []
    for i, r in enumerate(rows):
        r = {**base, **r}
        sec = r.pop("t")
        obs = r.pop("obs", sec + 1)
        key = f"{r['metric']}{r['statistic']}{r['bucket_le']}{sorted(r['labels'].items())}"
        out.append(
            {
                **r,
                "sample_id": f"s{i}",
                "series_id": key,
                "event_us": to_us(at(sec)),
                "observed_us": to_us(at(obs)),
            }
        )
    with engine.begin() as c:
        c.execute(insert(m.MetricSample), out)


@pytest.fixture
def repo(engine):
    return TelemetryRepository(engine)


def test_counter_reset_does_not_lose_or_invent_requests(engine, repo):
    add(engine, [{"t": 15 * i, "value": v} for i, v in enumerate([100, 110, 120, 5, 15])])
    r = repo.summary(scope(), "orders", Signal.REQUEST_RATE, at(0), at(60))
    assert r.value == pytest.approx((10 + 10 + 5 + 10) / 60, abs=1e-3)
    assert r.status == "ok"


def test_missing_metric_is_not_zero(repo):
    r = repo.summary(scope(), "orders", Signal.POOL_WAIT, at(0), at(60))
    assert (r.status, r.value) == ("no_data", None)


def test_zero_traffic_has_undefined_error_rate_but_valid_zero_rate(engine, repo):
    add(engine, [{"t": 15 * i, "value": 7} for i in range(5)])
    rate = repo.summary(scope(), "orders", Signal.REQUEST_RATE, at(0), at(60))
    err = repo.summary(scope(), "orders", Signal.ERROR_RATE, at(0), at(60))
    assert (rate.status, rate.value) == ("ok", 0)
    assert (err.status, err.value, err.reason) == ("no_data", None, "no_requests")


def test_error_rate_counts_5xx_only(engine, repo):
    add(
        engine,
        [
            {"t": 15 * i, "value": step * i, "labels": {"status": st}}
            for st, step in (("200", 6), ("404", 2), ("503", 2))
            for i in range(5)
        ],
    )
    r = repo.summary(scope(), "orders", Signal.ERROR_RATE, at(0), at(60))
    assert r.value == pytest.approx(0.2)
    assert r.sample_count == 40


def test_histogram_p95_uses_bucket_deltas_in_ms(engine, repo):
    h = {"metric": "db_pool_wait_seconds", "unit": "seconds", "labels": {}}
    rows = []
    for t, (a, b, n) in {0: (100, 100, 100), 15: (100, 100, 100), 30: (100, 120, 120),
                         45: (100, 150, 150), 60: (100, 200, 200)}.items():  # fmt: skip
        rows += [
            {**h, "t": t, "statistic": "bucket", "bucket_le": 0.1, "value": a},
            {**h, "t": t, "statistic": "bucket", "bucket_le": 0.2, "value": b},
            {**h, "t": t, "statistic": "count", "value": n},
        ]
    add(engine, rows)
    r = repo.summary(scope(), "orders", Signal.POOL_WAIT, at(0), at(60))
    assert (r.unit, r.sample_count) == ("ms", 100)
    assert r.value == pytest.approx(195)


def test_observations_after_the_cutoff_are_invisible(engine, repo):
    add(
        engine,
        [{"t": 15 * i, "value": 10 * i} for i in range(4)] + [{"t": 60, "obs": 500, "value": 999}],
    )
    live = repo.summary(scope(as_of=70), "orders", Signal.REQUEST_RATE, at(0), at(60))
    later = repo.summary(scope(as_of=600), "orders", Signal.REQUEST_RATE, at(0), at(60))
    # rate uses the 45 s actually observed, not the nominal 60 s
    assert live.value == pytest.approx(30 / 45, abs=1e-3)
    assert later.value == pytest.approx(999 / 60)


def test_other_runs_and_environments_are_isolated(engine, repo):
    add(engine, [{"t": 15 * i, "value": i} for i in range(5)])
    for other in (scope(run="r2"), scope(env="prod")):
        assert repo.summary(other, "orders", Signal.REQUEST_RATE, at(0), at(60)).status == "no_data"


def test_coverage_marks_gaps_partial(engine, repo):
    add(engine, [{"t": t, "value": t} for t in (0, 15, 120)])
    r = repo.summary(scope(), "orders", Signal.REQUEST_RATE, at(0), at(120))
    assert r.status == "partial" and r.coverage < 0.5


def test_quality_log_trace_and_change_queries_on_lab_data(engine, catalog, sessions, repo):
    s, manifest, root = sessions("S07")
    ingest_manifest(engine, manifest, root, catalog)
    f = s.truth["faults"][0]
    a, b = parse_iso(f["start_utc"]) + timedelta(seconds=30), parse_iso(f["end_utc"])
    sc = TelemetryScope(run_id=s.run_id, environment="local-demo", as_of=b)
    bad = repo.quality(sc, catalog.service("orders"), a, b)
    good = repo.quality(sc, catalog.service("payments"), a, b)
    assert "http_requests_total" in bad.missing_streams and not good.missing_streams
    assert bad.freshness_seconds > 60 > good.freshness_seconds
    logs = repo.log_templates(sc, "orders", a, b)
    assert logs[0].template_id == "REQUEST_COMPLETED" and logs[0].count > 10
    traces = repo.traces(sc, "orders", a, b, limit=3)
    assert traces and traces[0].duration_ms >= traces[-1].duration_ms
    assert {x.service for x in traces[0].spans} == {"gateway", "orders", "payments"}
    assert isinstance(repo.changes(sc, "orders", a, b), list)
    series = repo.series(sc, "payments", Signal.LATENCY_P95, a, b, step_seconds=60)
    assert len(series) in (3, 4)


def requests(route, status, points):
    return [{"t": t, "value": v, "labels": {"route": route, "status": status}} for t, v in points]


def test_endpoints_count_requests_and_errors_per_route(engine, repo):
    add(
        engine,
        requests("/a", "200", [(0, 100), (15, 110), (30, 120)])
        + requests("/a", "404", [(0, 5), (15, 6), (30, 7)])
        # The first error creates the series, so its first sample already holds errors.
        + requests("/a", "500", [(15, 3), (30, 4)])
        # A restart sets the counter back to zero.
        + requests("/b", "200", [(0, 50), (15, 2), (30, 5)])
        + requests("/idle", "200", [(0, 9), (15, 9), (30, 9)]),
    )
    found = {
        e.route: (e.requests, e.errors) for e in repo.endpoints(scope(), "orders", at(0), at(30))
    }
    assert found == {"/a": (26, 4), "/b": (5, 0)}


def test_endpoints_do_not_count_what_happened_before_the_window(engine, repo):
    add(
        engine,
        requests("/a", "500", [(0, 40), (15, 41), (30, 42), (45, 90)])
        + requests("/a", "200", [(0, 1), (15, 1), (30, 1), (45, 1)]),
    )
    assert [e.errors for e in repo.endpoints(scope(), "orders", at(15), at(30))] == [1]
    # When recording starts inside the window, the first totals are history, not new requests.
    assert [e.errors for e in repo.endpoints(scope(), "orders", at(-60), at(30))] == [2]


def test_endpoints_measure_response_time_per_route(engine, repo):
    def histogram(route, buckets):
        return [
            {"t": t, "value": v * i, "metric": "http_request_duration_seconds", "bucket_le": le,
             "statistic": "bucket" if le else "count", "labels": {"route": route}}
            for i, t in enumerate((0, 15)) for le, v in buckets
        ]  # fmt: skip

    add(
        engine,
        requests("/slow", "200", [(0, 0), (15, 100)])
        + requests("/fast", "200", [(0, 0), (15, 100)])
        + histogram("/slow", [(0.1, 0), (1.0, 100), (None, 100)])
        + histogram("/fast", [(0.1, 100), (1.0, 100), (None, 100)]),
    )
    found = {e.route: e.p95_ms for e in repo.endpoints(scope(), "orders", at(0), at(15))}
    assert found == {"/slow": pytest.approx(955), "/fast": pytest.approx(95)}


def test_endpoints_need_route_labels(engine, repo):
    add(engine, [{"t": 15 * i, "value": 10 * i} for i in range(3)])
    assert repo.endpoints(scope(), "orders", at(0), at(30)) == []
