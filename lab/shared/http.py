from __future__ import annotations

from fastapi import FastAPI, Response
from opentelemetry import trace
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from lab.shared.recorder import ServiceMetrics


def base_app(name: str, metrics: ServiceMetrics) -> FastAPI:
    app = FastAPI(title=f"OpsPilot lab {name}", docs_url=None, redoc_url=None)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": name}

    @app.get("/metrics")
    async def prom() -> Response:
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    return app


def trace_id() -> str:
    return trace.format_trace_id(trace.get_current_span().get_span_context().trace_id)
