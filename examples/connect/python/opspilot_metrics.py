"""Metrics for OpsPilot in a FastAPI application. Needs: pip install prometheus-client

`add_metrics(app)` measures every request and, without further changes, SQLAlchemy and PyMongo queries and
calls made with httpx or requests. Call it before you create a MongoDB client.
"""

import importlib.util
import os
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache, wraps
from typing import Any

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
    """Adds GET /metrics and measures requests, queries and outgoing calls."""
    _watch_libraries()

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


@cache  # once per process
def _watch_libraries() -> None:
    """Hooks into the libraries that are installed. Others are skipped."""
    if importlib.util.find_spec("sqlalchemy"):
        _watch_sqlalchemy()
    if importlib.util.find_spec("pymongo"):
        _watch_pymongo()
    if importlib.util.find_spec("httpx"):
        import httpx

        httpx.Client.send = _measured(httpx.Client.send)  # type: ignore[method-assign]
        httpx.AsyncClient.send = _measured_async(httpx.AsyncClient.send)  # type: ignore[method-assign]
    if importlib.util.find_spec("requests"):
        import requests

        requests.Session.send = _measured(requests.Session.send)  # type: ignore[method-assign]


def _watch_sqlalchemy() -> None:
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    def before(
        conn: Any, cursor: Any, statement: Any, params: Any, context: Any, many: Any
    ) -> None:
        conn.info.setdefault("opspilot_started", []).append(time.perf_counter())

    def after(conn: Any, cursor: Any, statement: Any, params: Any, context: Any, many: Any) -> None:
        QUERIES.observe(time.perf_counter() - conn.info["opspilot_started"].pop())

    def failed(context: Any) -> None:
        started = context.connection.info.get("opspilot_started") if context.connection else None
        if started:
            QUERIES.observe(time.perf_counter() - started.pop())

    event.listen(Engine, "before_cursor_execute", before)
    event.listen(Engine, "after_cursor_execute", after)
    event.listen(Engine, "handle_error", failed)


def _watch_pymongo() -> None:
    from pymongo import monitoring

    class Listener(monitoring.CommandListener):
        def started(self, event: Any) -> None:
            pass

        def succeeded(self, event: Any) -> None:
            QUERIES.observe(event.duration_micros / 1e6)

        failed = succeeded

    monitoring.register(Listener())


def _host(url: Any) -> str:
    from urllib.parse import urlsplit

    parts = urlsplit(str(url))
    return parts.hostname if parts.port in (None, 80, 443) else f"{parts.hostname}:{parts.port}"


def _measured(send: Any) -> Any:
    @wraps(send)
    def wrapper(self: Any, request: Any, *args: Any, **kwargs: Any) -> Any:
        with call_dependency(_host(request.url)) as call:
            response = send(self, request, *args, **kwargs)
            call.status = response.status_code
            return response

    return wrapper


def _measured_async(send: Any) -> Any:
    @wraps(send)
    async def wrapper(self: Any, request: Any, *args: Any, **kwargs: Any) -> Any:
        with call_dependency(_host(request.url)) as call:
            response = await send(self, request, *args, **kwargs)
            call.status = response.status_code
            return response

    return wrapper
