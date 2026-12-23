"""The files that docs/connect-your-project.md tells people to copy must keep working."""

import importlib.util
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from opspilot.catalog import load_catalog
from opspilot.detection.config import load_detection_config
from opspilot.verification.policy import load_policy

ROOT = Path("examples/connect")


def test_example_settings_load_and_agree_with_each_other():
    catalog = load_catalog(ROOT / "configs/services.yaml")
    load_detection_config(ROOT / "configs/detection.yaml")
    assert load_policy(ROOT / "configs/evidence_policy.yaml").causes
    for name in ("agent.yaml", "retrieval.yaml"):
        assert (ROOT / "configs" / name).read_text("utf-8") == Path("configs", name).read_text(
            "utf-8"
        )
    prometheus = yaml.safe_load((ROOT / "configs/prometheus.yml").read_text("utf-8"))
    targets = prometheus["scrape_configs"][0]["static_configs"]
    assert [t["labels"]["service"] for t in targets] == catalog.ids


@pytest.fixture(scope="module")
def module():
    spec = importlib.util.spec_from_file_location(
        "opspilot_metrics", ROOT / "python/opspilot_metrics.py"
    )
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def test_fastapi_example_measures_requests_queries_and_calls(module, monkeypatch):
    app = FastAPI()
    module.add_metrics(app)

    @app.get("/orders/{order_id}")
    async def order(order_id: int):
        with module.time_query():
            pass
        with module.call_dependency("pricing") as call:
            call.status = 502
        raise RuntimeError("boom")

    client = TestClient(app, raise_server_exceptions=False)
    idle = client.get("/metrics").text
    assert 'http_requests_total{route="unmatched",status="200"} 0.0' in idle
    assert client.get("/orders/7").status_code == 500
    text = client.get("/metrics").text
    assert 'http_requests_total{route="/orders/{order_id}",status="500"} 1.0' in text
    assert "db_query_duration_seconds_count 1.0" in text
    assert 'dependency_requests_total{dependency="pricing",status="502"} 1.0' in text

    monkeypatch.setenv("METRICS_TOKEN", "secret")
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer secret"}).status_code == 200
