"""The network adapter reuses the engine; only configuration and synthetic data differ."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from lab.isp import SCENARIOS, write_link_session
from opspilot.api.app import create_app
from opspilot.knowledge.embed import HashEmbedder
from opspilot.runtime import Runtime
from opspilot.settings import Settings
from opspilot.storage import models as m
from opspilot.storage.db import session_scope
from opspilot.timeutil import from_us


@pytest.fixture
def isp(tmp_path):
    st = Settings(
        _env_file=None, database_url=f"sqlite:///{(tmp_path / 'o.db').as_posix()}", checkpoint_db=tmp_path / "c.db",
        index_dir=tmp_path / "i", data_root=tmp_path / "data", config_dir="configs/isp", llm_enabled=False,
    )  # fmt: skip
    rt = Runtime(st, embedder=HashEmbedder())
    yield rt
    rt.close()


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_link_incident_end_to_end(isp, scenario):
    expected = SCENARIOS[scenario]
    r = isp.ingest(write_link_session(scenario, isp.settings.data_root, seed=5))
    isp.replay(r.run_id)
    with session_scope(isp.engine) as s:
        incidents = s.scalars(select(m.Incident)).all()
        assert s.get(m.IngestionRun, r.run_id).source_kind == "synthetic_isp"
    if expected.cause is None:
        assert incidents == []
        return
    [inc] = incidents
    assert expected.link in inc.services
    as_of = from_us(inc.start_us) + timedelta(seconds=180)
    inv = isp.queue.request_investigation(
        inc.incident_id, as_of, "playbook", "t", "k"
    ).investigation_id
    isp.worker.run_once()
    with session_scope(isp.engine) as s:
        rep = s.scalar(select(m.Report).where(m.Report.investigation_id == inv))
    assert rep.disposition == "supported_hypothesis"
    top = rep.payload["hypotheses"][0]
    assert (top["cause_id"], top["affected_component"]) == (expected.cause, expected.link)
    assert any("synthetic" in x for x in rep.payload["limitations"])


def test_dashboard_api_offers_link_signals(isp):
    r = isp.ingest(write_link_session("saturation", isp.settings.data_root, seed=5))
    app = create_app(isp.settings, isp, start_worker=False)
    c = TestClient(app, base_url="http://127.0.0.1")
    app.state.runtime = isp
    d = c.get("/api/v1/services").json()
    assert d["signals"] == ["link_utilization", "link_packet_loss", "link_latency"]
    assert d["run_id"] == r.run_id
    assert [h["signal"] for h in d["items"][0]["headline"]] == d["signals"]
    assert all(h["value"] is not None for h in d["items"][0]["headline"])
