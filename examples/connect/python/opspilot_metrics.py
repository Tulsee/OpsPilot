"""Metrics for OpsPilot in a FastAPI application. Needs: pip install prometheus-client"""

import os
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import FastAPI, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)

REGISTRY = CollectorRegistry()
REQUESTS = Counter(
    "http_requests_total", "Finished requests", ["route", "status"], registry=REGISTRY
)
DURATION = Histogram("http_request_duration_seconds", "Request time", ["route"], registry=REGISTRY)
QUERIES = Histogram("db_query_duration_seconds", "Database query time", registry=REGISTRY)
CALLS = Counter(
    "dependency_requests_total", "Calls to other services", ["dependency", "status"],
    registry=REGISTRY,
)  # fmt: skip
CALL_DURATION = Histogram(
    "dependency_request_duration_seconds", "Time of calls to other services", ["dependency"],
    registry=REGISTRY,
)  # fmt: skip
# Exist from the start, so an idle service is not mistaken for one without measurements.
REQUESTS.labels("unmatched", "200")
DURATION.labels("unmatched")


def add_metrics(app: FastAPI) -> None:
    """Adds GET /metrics and measures every other request."""

    @app.get("/metrics", include_in_schema=False)
    def metrics(request: Request) -> Response:
        token = os.environ.get("METRICS_TOKEN")
        given = request.headers.get("authorization", "")
        if token and not secrets.compare_digest(given.encode(), f"Bearer {token}".encode()):
            return Response(status_code=401)
        return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)

    @app.middleware("http")
    async def measure(request: Request, call_next):  # type: ignore[no-untyped-def]
        if request.url.path == "/metrics":
            return await call_next(request)
        started, status = time.perf_counter(), 500  # an unhandled exception is a 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            # The route pattern (/users/{id}), never the real URL: IDs would create endless series.
            route = getattr(request.scope.get("route"), "path", "unmatched")
            REQUESTS.labels(route, str(status)).inc()
            DURATION.labels(route).observe(time.perf_counter() - started)


@contextmanager
def time_query() -> Iterator[None]:
    """Measures one database query. Also works around `await`."""
    started = time.perf_counter()
    try:
        yield
    finally:
        QUERIES.observe(time.perf_counter() - started)


class Call:
    status: int = 200


@contextmanager
def call_dependency(dependency: str) -> Iterator[Call]:
    """Measures one call to another service. Set `call.status` to the status it returned."""
    started, call = time.perf_counter(), Call()
    try:
        yield call
    except Exception as error:
        response = getattr(error, "response", None)
        call.status = getattr(response, "status_code", 503)  # no answer counts as 503
        raise
    finally:
        CALLS.labels(dependency, str(call.status)).inc()
        CALL_DURATION.labels(dependency).observe(time.perf_counter() - started)
