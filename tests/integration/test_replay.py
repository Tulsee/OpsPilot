from datetime import timedelta

import pytest
from sqlalchemy import func, select

from opspilot.detection.config import load_detection_config
from opspilot.detection.features import FeatureRow
from opspilot.detection.replay import build_features, replay_run
from opspilot.detection.rules import Finding, RuleDetector
from opspilot.incidents.manager import ConflictError, IncidentManager
from opspilot.storage import models as m
from opspilot.storage.db import session_scope
from opspilot.telemetry.repository import TelemetryRepository
from opspilot.timeutil import parse_iso, to_us

T0 = parse_iso("2026-12-01T10:00:00Z")
CFG = load_detection_config("configs/detection.yaml")


@pytest.fixture
def replay(lab_db, catalog):
    def go(scenario, times=1):
        engine, s, rows = lab_db(scenario)
        for _ in range(times):
            replay_run(engine, catalog, s.run_id, [RuleDetector(CFG)], CFG, rows)
        with session_scope(engine) as db:
            incidents = list(db.scalars(select(m.Incident).order_by(m.Incident.number)))
            alerts = db.scalar(select(func.count()).select_from(m.Alert))
            assert alerts == db.scalar(select(func.count()).select_from(m.IncidentAlert))
        return s, incidents

    return go


@pytest.mark.parametrize("scenario", ["S00", "S08"])
def test_healthy_sessions_open_no_incident(replay, scenario):
    assert replay(scenario)[1] == []


@pytest.mark.parametrize(
    ("scenario", "services"),
    [
        ("S01", {"gateway", "orders", "payments"}),
        ("S02", {"gateway", "orders", "payments"}),
        ("S03", {"gateway", "orders"}),
        ("S05", {"gateway", "orders"}),
        ("S06", {"gateway", "orders"}),
        ("S07", {"orders"}),
    ],
)
def test_fault_opens_exactly_one_correlated_incident(replay, scenario, services):
    s, incidents = replay(scenario)
    assert len(incidents) == 1
    inc = incidents[0]
    assert set(inc.services) == services
    onset = to_us(parse_iso(s.truth["faults"][0]["start_utc"]))
    assert -60e6 <= inc.start_us - onset <= 180e6
    assert inc.status == "RESOLVED"  # closed only after sustained recovery
    if scenario != "S07":
        assert inc.impact["request_count"] > 0
    for cause in s.truth["causes"]:
        assert cause not in inc.title


def test_replaying_twice_changes_nothing(replay):
    _, once = replay("S03")
    _, twice = replay("S03", times=2)

    def snap(rows):
        return [(i.incident_id, i.version, i.last_seen_us, i.status, i.impact) for i in rows]

    assert snap(once) == snap(twice)


def test_features_use_only_data_visible_when_the_window_closed(lab_db, catalog):
    engine, s, rows = lab_db("S03")
    assert {r.service for r in rows} == set(catalog.ids)
    assert not {"cause", "scenario", "label"} & set(rows[0].features)
    onset = parse_iso(s.truth["faults"][0]["start_utc"])
    orders = [r for r in rows if r.service == "orders"]
    before = [r.features["pool_wait_p95_ms"] for r in orders if r.end <= onset]
    during = [
        r.features["pool_wait_p95_ms"]
        for r in orders
        if onset < r.start < onset + timedelta(minutes=3)
    ]
    assert max(before) < 60 < 500 < min(during)
    # recomputing from the database gives the same rows
    again = build_features(TelemetryRepository(engine), catalog, s.run_id)
    assert again == rows


def finding(service, minute, signal="high_latency", family="application"):
    a = T0 + timedelta(minutes=minute)
    r = FeatureRow("r1", service, a, a + timedelta(minutes=1), {})
    return Finding(r, signal, "p95_ms", 900.0, 900.0, 500.0, "medium", family, "rules-1")


class Manager(IncidentManager):
    def add(self, *args):
        f = finding(*args)
        return self.record("local-demo", f, f.row.start)


@pytest.fixture
def manager(engine, catalog):
    return Manager(engine, catalog, CFG)


def test_unrelated_simultaneous_failures_stay_separate(engine, manager):
    a = manager.add("payments", 0)
    b = manager.add("gateway", 0)
    c = manager.add("orders", 0, "telemetry_missing", "quality")
    assert len({a, b, c}) == 3  # gateway and payments are not direct neighbours


def test_neighbour_alert_joins_open_incident_within_gap(manager):
    a = manager.add("payments", 0)
    assert manager.add("orders", 1) == a
    assert manager.add("gateway", 2) == a
    assert manager.add("orders", 30, "high_error_rate") != a


def test_lifecycle_uses_versions_and_keeps_history(engine, manager):
    inc = manager.add("orders", 0)
    v = manager.get(inc).version
    manager.acknowledge(inc, "alice", v)
    with pytest.raises(ConflictError):
        manager.resolve(inc, "bob", v, "stale version")
    manager.resolve(inc, "bob", v + 1, "fixed upstream")
    assert manager.get(inc).status == "RESOLVED"
    manager.add("orders", 2, "high_error_rate")
    assert manager.get(inc).status == "REOPENED"
    kinds = [e.kind for e in manager.events(inc)]
    assert kinds == ["opened", "acknowledged", "resolved", "alert_added", "reopened"]


def test_manual_incident_for_missed_fault(lab_db, catalog):
    engine, s, _ = lab_db("S00")
    manager = Manager(engine, catalog, CFG)
    a, b = TelemetryRepository(engine).run_bounds(s.run_id)
    inc = manager.create_manual(
        "local-demo", s.run_id, ["orders"], a, b, "Orders feels slow", "alice"
    )
    assert manager.get(inc).origin == "manual"
    with pytest.raises(ValueError, match="recorded"):
        manager.create_manual(
            "local-demo", s.run_id, ["orders"], a, b + timedelta(days=1), "x", "a"
        )
    with pytest.raises(ValueError, match="service"):
        manager.create_manual("local-demo", s.run_id, ["nope"], a, b, "x", "a")
