from datetime import timedelta

import pytest
from sqlalchemy import select

from opspilot.agent.steps import InvestigationSteps
from opspilot.detection.config import load_detection_config
from opspilot.detection.replay import replay_run
from opspilot.detection.rules import RuleDetector
from opspilot.incidents.manager import IncidentManager
from opspilot.investigation import create_investigation
from opspilot.knowledge.config import load_retrieval_config
from opspilot.knowledge.embed import HashEmbedder
from opspilot.knowledge.index import KnowledgeIndex
from opspilot.reports.render import render_markdown
from opspilot.storage import models as m
from opspilot.storage.db import session_scope
from opspilot.telemetry.repository import TelemetryRepository
from opspilot.timeutil import from_us
from opspilot.tools.config import load_agent_config
from opspilot.tools.ledger import EvidenceLedger
from opspilot.verification.policy import load_policy

CFG = load_detection_config("configs/detection.yaml")
AGENT = load_agent_config("configs/agent.yaml")


@pytest.fixture
def investigate(lab_db, catalog, tmp_path):
    opened = []

    def go(scenario, as_of_s=180):
        engine, s, rows = lab_db(scenario)
        replay_run(engine, catalog, s.run_id, [RuleDetector(CFG)], CFG, rows)
        with session_scope(engine) as db:
            inc = db.scalars(select(m.Incident)).first()
        if inc is None:  # healthy session: investigate a manually created incident
            a, b = TelemetryRepository(engine).run_bounds(s.run_id)
            manual = IncidentManager(engine, catalog, CFG).create_manual(
                "local-demo", s.run_id, ["orders"], a + timedelta(minutes=6), a + timedelta(minutes=9), "check", "t"
            )  # fmt: skip
            with session_scope(engine) as db:
                inc = db.get(m.Incident, manual)
        index = KnowledgeIndex(
            engine,
            tmp_path / "idx",
            HashEmbedder(),
            load_retrieval_config("configs/retrieval.yaml"),
        )
        opened.append(index)
        index.build("knowledge")
        as_of = from_us(inc.start_us) + timedelta(seconds=as_of_s)
        inv = create_investigation(engine, catalog, inc.incident_id, as_of, "playbook", AGENT, "t")
        steps = InvestigationSteps(
            engine, catalog, index, AGENT, load_policy("configs/evidence_policy.yaml"), None
        )
        return s, engine, inv, steps.run_inline(inv)

    yield go
    for i in opened:
        i.close()


@pytest.mark.parametrize(
    "sid", ["S00", "S01", "S02", "S03", "S04", "S05", "S06", "S07", "S08", "S09", "S10"]
)
def test_playbook_disposition_matches_available_evidence(investigate, sid):
    s, engine, inv, state = investigate(sid)
    with session_scope(engine) as db:
        report = db.scalar(select(m.Report).where(m.Report.investigation_id == inv))
        calls = len(db.scalars(select(m.ToolCall)).all())
    p = report.payload
    assert report.disposition in s.truth["expected_dispositions"]
    if s.truth["expected_dispositions"] == ["supported_hypothesis"]:
        assert p["hypotheses"][0]["cause_id"] == s.truth["causes"][0]
    if sid == "S09":
        assert set(s.truth["causes"]) <= {h["cause_id"] for h in p["hypotheses"]}
    assert calls <= 12
    # every citation in the report resolves
    known = {e.evidence_id for e in EvidenceLedger(engine, inv).all()}
    for h in p["hypotheses"]:
        assert (
            set(h["supporting_evidence_ids"] + h["counterevidence_ids"] + h["guidance_ids"])
            <= known
        )
    text = render_markdown(p)
    for heading in (
        "Impact",
        "Timeline",
        "Hypotheses",
        "Missing observations",
        "Next checks",
        "Disposition",
        "Review",
    ):
        assert f"## {heading}" in text
    assert "No system changes were executed" in text
    assert "scenario" not in text.lower()


def test_retrieval_outage_still_yields_a_report(investigate, monkeypatch):
    monkeypatch.setattr(KnowledgeIndex, "search", lambda *a, **k: 1 / 0)
    _, engine, inv, state = investigate("S03")
    with session_scope(engine) as db:
        report = db.scalar(select(m.Report).where(m.Report.investigation_id == inv))
    assert report.disposition == "supported_hypothesis"
    assert any("guidance" in w.lower() for w in report.payload["warnings"])


def test_rendered_report_escapes_untrusted_text(investigate):
    _, engine, inv, _ = investigate("S03")
    with session_scope(engine) as db:
        p = dict(db.scalar(select(m.Report)).payload)
    p["incident"] = {**p["incident"], "title": "<script>alert(1)</script> [x](javascript:alert(1))"}
    text = render_markdown(p)
    assert "<script>" not in text and "](javascript" not in text


@pytest.mark.parametrize("sid", ["S02", "S03", "S05", "S07"])
def test_statements_rendered_from_facts_count_as_verified_numbers(investigate, sid):
    from opspilot.verification.facts import describe, unverified_numbers

    _, engine, inv, _ = investigate(sid)
    evidence = EvidenceLedger(engine, inv).all()
    facts = [e for e in evidence if e.kind != "document"]
    assert facts
    for e in facts:
        assert unverified_numbers(describe(e), [e]) == [], describe(e)
    assert unverified_numbers("orders latency rose to 987654 ms", facts) == ["987654"]
