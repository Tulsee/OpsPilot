"""Application factory: health, metrics, API routes, error mapping and the built frontend."""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException

from opspilot.agent.llm import OllamaProvider
from opspilot.api.routes import router
from opspilot.api.security import authenticate, guard, problem
from opspilot.incidents.manager import ConflictError
from opspilot.investigation import InvalidCutoff
from opspilot.jobs.queue import IdempotencyConflict, QueueFull
from opspilot.observability import METRICS
from opspilot.operations import StorageLow, require_space
from opspilot.reports.review import ReviewConflict, ReviewInvalid
from opspilot.runtime import Runtime
from opspilot.settings import Settings
from opspilot.storage import models as m
from opspilot.storage.db import session_scope

log = logging.getLogger(__name__)
CODES = {400: "bad_request", 401: "unauthorized", 403: "forbidden", 404: "not_found",
         405: "method_not_allowed", 422: "invalid_request"}  # fmt: skip


def _handlers(app: FastAPI) -> None:
    def on(exc: type[Exception], status: int, code: str, message: str | None = None) -> None:
        async def handle(_: Request, e: Exception) -> JSONResponse:
            return problem(status, code, message or str(e))

        app.add_exception_handler(exc, handle)

    on(IdempotencyConflict, 409, "idempotency_conflict")
    on(ConflictError, 409, "conflict")
    on(ReviewConflict, 409, "conflict")
    on(QueueFull, 429, "queue_full")
    on(StorageLow, 503, "storage_low")
    on(InvalidCutoff, 422, "invalid_cutoff")
    on(ReviewInvalid, 422, "invalid_review")
    on(ValueError, 422, "invalid_request")
    on(KeyError, 404, "not_found", "not found")
    on(OperationalError, 503, "database_unavailable", "the database is temporarily unavailable")
    on(Exception, 500, "internal_error", "an internal error occurred")

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, e: HTTPException) -> JSONResponse:
        return problem(e.status_code, CODES.get(e.status_code, "error"), str(e.detail))

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, e: RequestValidationError) -> JSONResponse:
        # field names and reasons only; submitted values are not echoed
        where = "; ".join(f"{'.'.join(map(str, x['loc'][1:]))}: {x['msg']}" for x in e.errors()[:5])
        return problem(422, "invalid_request", where)


def _readiness(rt: Runtime) -> tuple[bool, dict[str, str]]:
    checks = {"database": "ok", "worker": "ok" if rt.worker.alive else "stopped"}
    try:
        with rt.engine.connect() as c:
            c.execute(text("SELECT 1"))
    except Exception:
        checks["database"] = "unavailable"
    try:
        checks["knowledge_index"] = "ok" if rt.index.version else "not_built"
    except Exception:
        checks["knowledge_index"] = "unavailable"
    try:
        require_space(rt.settings.checkpoint_db.parent)
        checks["disk"] = "ok"
    except StorageLow:
        checks["disk"] = "low"
    if rt.live:
        checks["prometheus"] = "ok" if rt.live.state.available else "degraded"
    provider = getattr(rt.steps.model, "provider", None)
    if provider is None:
        checks["model"] = "disabled"
    elif isinstance(provider, OllamaProvider):
        checks["model"] = "ok" if provider.available() else "degraded"
    else:
        checks["model"] = "ok"
    # Model and index problems degrade investigations; they do not make the service unready.
    return checks["database"] == "ok" and checks["worker"] == "ok", checks


def create_app(
    settings: Settings | None = None, runtime: Runtime | None = None, start_worker: bool = True
) -> FastAPI:
    st = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        rt = runtime or Runtime(st)
        app.state.runtime = rt
        if start_worker:
            rt.start_background()
        yield
        rt.close()

    app = FastAPI(
        title="OpsPilot", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None,
        description="Read-only incident investigation. No endpoint can change an operated system.",
    )  # fmt: skip
    app.state.settings = st
    _handlers(app)

    @app.middleware("http")
    async def measure(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        started = time.perf_counter()
        response = await call_next(request)
        route: Any = request.scope.get("route")
        path = getattr(route, "path", "unmatched")
        METRICS.http.labels(request.method, path, response.status_code).observe(
            time.perf_counter() - started
        )
        return response

    app.middleware("http")(guard(st))

    @app.get("/health/live", tags=["health"])
    def live() -> dict[str, str]:
        return {"status": "alive"}

    @app.get("/health/ready", tags=["health"])
    def ready(request: Request) -> JSONResponse:
        ok, checks = _readiness(request.app.state.runtime)
        return JSONResponse({"ready": ok, "checks": checks}, 200 if ok else 503)

    @app.get("/metrics", tags=["health"], dependencies=[Depends(authenticate)])
    def metrics(request: Request) -> Response:
        with session_scope(request.app.state.runtime.engine) as s:
            waiting = select(func.count()).select_from(m.Job).where(m.Job.status == "QUEUED")
            METRICS.queue_depth.set(s.scalar(waiting) or 0)
        return Response(generate_latest(METRICS.registry), media_type=CONTENT_TYPE_LATEST)

    app.include_router(router)
    dist = st.frontend_dir.resolve()
    if (dist / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        # FastAPI's own page loads scripts from a CDN, which the security policy blocks
        @app.get("/docs", include_in_schema=False)
        def docs() -> FileResponse:
            return FileResponse(dist / "assets" / "api-docs" / "index.html")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            if path.startswith(("api/", "health/")):
                raise HTTPException(404, "not found")
            return FileResponse(dist / "index.html")

    return app
