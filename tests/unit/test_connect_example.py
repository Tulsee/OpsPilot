"""The files that docs/connect-your-project.md tells people to copy must keep working."""

import importlib.util
from pathlib import Path

import httpx
import pytest
import sqlalchemy as sa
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
    with pytest.MonkeyPatch.context() as patch:  # restores the libraries afterwards
        patch.setattr(httpx.Client, "send", httpx.Client.send)
        patch.setattr(httpx.AsyncClient, "send", httpx.AsyncClient.send)
        yield loaded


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


def test_fastapi_example_measures_libraries_without_changes_to_the_code(module):
    module.add_metrics(FastAPI())
    module.add_metrics(FastAPI())  # a second application must not count everything twice
    engine = sa.create_engine("sqlite://")

    def value(name, **labels):
        return module.REGISTRY.get_sample_value(name, labels) or 0

    queries = value("db_query_duration_seconds_count")
    with engine.connect() as c:
        c.execute(sa.text("select 1"))
        with pytest.raises(sa.exc.OperationalError):
            c.execute(sa.text("select * from missing"))
    assert value("db_query_duration_seconds_count") == queries + 2

    def answer(request):
        if request.url.path == "/down":
            raise httpx.ConnectError("refused")
        return httpx.Response(500)

    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        client.get("https://pricing.test/orders/7")
        with pytest.raises(httpx.ConnectError):
            client.get("http://localhost:9000/down")
    calls = "dependency_requests_total"
    assert value(calls, dependency="pricing.test", status="500") == 1
    assert value(calls, dependency="localhost:9000", status="503") == 1
