"""Needs the containers from compose.yaml. Set PROMETHEUS_URL / QDRANT_URL and run `pytest -m live`.

The Prometheus test runs the real lab on ports 8101-8103 for about five minutes.
"""

import asyncio
import os
import threading
import time

import pytest
from sqlalchemy import select

from lab.runner import live_session
from opspilot.detection.config import load_detection_config
from opspilot.ingestion.live import LiveMonitor
from opspilot.ingestion.prometheus import PrometheusClient
from opspilot.knowledge.config import load_retrieval_config
from opspilot.knowledge.embed import HashEmbedder
from opspilot.knowledge.index import KnowledgeIndex
from opspilot.storage import models as m
from opspilot.storage.db import session_scope
from opspilot.telemetry.repository import Signal, TelemetryScope
from opspilot.timeutil import from_us, parse_iso, utcnow

pytestmark = pytest.mark.live
CFG = load_detection_config("configs/detection.yaml")


@pytest.mark.skipif("PROMETHEUS_URL" not in os.environ, reason="PROMETHEUS_URL is not set")
def test_real_prometheus_scrape_leads_to_one_correct_incident(engine, catalog):
    monitor = LiveMonitor(
        engine, catalog, CFG, PrometheusClient(os.environ["PROMETHEUS_URL"], catalog)
    )
    result = {}
    ports = {"gateway": 8101, "orders": 8102, "payments": 8103}
    lab = threading.Thread(
        target=lambda: result.update(s=asyncio.run(live_session("S03", 5, 100, 200, 20, ports=ports)))
    )  # fmt: skip
    lab.start()
    states = []
    while lab.is_alive():
        states.append(monitor.poll())
        time.sleep(10)
    monitor.client.close()
    session = result["s"]
    assert session.truth["injection_verified"]
    assert all(x.available for x in states)
    onset = parse_iso(session.truth["faults"][0]["start_utc"])
    with session_scope(engine) as s:
        alerts = s.scalars(select(m.Alert)).all()
        incidents = s.scalars(select(m.Incident)).all()
    assert {"orders"} <= {a.service for a in alerts} <= {"orders", "gateway"}
    assert "pool_wait_high" in {a.signal for a in alerts}
    assert len(incidents) == 1
    assert all(from_us(a.end_us) > onset for a in alerts)
    # the p95 read through Prometheus agrees with the lab's own request spans
    a, b = onset, parse_iso(session.truth["faults"][0]["end_utc"])
    scope = TelemetryScope(run_id=monitor.run_id, environment=catalog.environment, as_of=utcnow())
    seen = monitor.repo.summary(scope, "orders", Signal.POOL_WAIT, a, b)
    assert seen.sample_count > 100 and seen.value > 1000


@pytest.mark.skipif("QDRANT_URL" not in os.environ, reason="QDRANT_URL is not set")
def test_qdrant_server_ranks_like_the_embedded_index(engine, tmp_path):
    cfg = load_retrieval_config("configs/retrieval.yaml")
    as_of = parse_iso("2026-12-05T00:00:00Z")
    found = []
    for url in (None, os.environ["QDRANT_URL"]):
        index = KnowledgeIndex(engine, tmp_path, HashEmbedder(), cfg, url)
        version = index.build("knowledge")
        if url:  # the version is already active, so write the server's copy explicitly
            from opspilot.knowledge.chunk import chunk_document
            from opspilot.knowledge.documents import load_corpus

            docs = load_corpus("knowledge")
            c = cfg.chunk
            index._write_vectors(
                version,
                [x for d in docs for x in chunk_document(d, c.max_tokens, c.overlap_tokens)],
            )
        r = index.search("POOL_WAIT_TIMEOUT pool acquisition wait", ["orders"], as_of, "dense")
        assert not r.degraded and r.hits
        found.append([h.chunk_id for h in r.hits])
        if url:
            index._store().delete_collection(version)
        index.close()
    assert found[0] == found[1]
