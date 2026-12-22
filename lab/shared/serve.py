"""Runs the three real HTTP demo services on loopback ports, instrumented with OpenTelemetry."""

from __future__ import annotations

import asyncio
import contextlib
import random
import socket
import time
from collections.abc import Iterator
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.trace import SpanKind, StatusCode, format_span_id, format_trace_id

from lab.gateway.app import create_gateway
from lab.orders.app import create_orders
from lab.payments.app import create_payments
from lab.shared.behavior import FaultController, LabModel
from lab.shared.recorder import DEPENDENCY, Recorder


class _CanonicalSpans(SpanProcessor):
    """Exports finished spans locally with allowlisted attributes only."""

    def __init__(self, service: str, rec: Recorder) -> None:
        self.service, self.rec = service, rec

    def on_end(self, span: ReadableSpan) -> None:
        if span.context is None or span.start_time is None or span.end_time is None:
            return
        raw = dict(span.attributes or {})
        status = raw.get("http.status_code", raw.get("http.response.status_code"))
        attrs: dict[str, Any] = {} if status is None else {"status": status}
        name = span.name
        if span.kind is SpanKind.CLIENT:
            attrs["dependency"] = DEPENDENCY[self.service]
            name = f"call {DEPENDENCY[self.service]}"
        failed = span.status.status_code is StatusCode.ERROR or (status or 0) >= 500  # type: ignore[operator]
        self.rec.span(
            self.service,
            format_trace_id(span.context.trace_id),
            format_span_id(span.context.span_id),
            format_span_id(span.parent.span_id) if span.parent else None,
            name,
            span.start_time / 1e9,
            span.end_time / 1e9,
            not failed,
            **attrs,
        )


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


def _bind(port: int) -> socket.socket:
    s = socket.socket()
    s.bind(("127.0.0.1", port))
    return s


class LabCluster:
    """``async with LabCluster(...)`` starts all services and always tears them down."""

    def __init__(
        self,
        seed: int,
        controller: FaultController,
        run_id: str = "run-live",
        ports: dict[str, int] | None = None,
    ) -> None:
        rng = random.Random(seed)
        self.recorder = Recorder(run_id, rng)
        self.model = LabModel(rng, controller)
        self._requested = ports or {}
        self.ports: dict[str, int] = {}
        self._servers: list[_Server] = []
        self._tasks: list[asyncio.Task[None]] = []
        self._clients: list[httpx.AsyncClient] = []
        self._providers: list[TracerProvider] = []

    def _client(self, dep: str, provider: TracerProvider) -> httpx.AsyncClient:
        c = httpx.AsyncClient(base_url=f"http://127.0.0.1:{self.ports[dep]}", timeout=5)
        HTTPXClientInstrumentor.instrument_client(c, tracer_provider=provider)
        self._clients.append(c)
        return c

    async def __aenter__(self) -> LabCluster:
        socks = {s: _bind(self._requested.get(s, 0)) for s in ("payments", "orders", "gateway")}
        self.ports = {s: sock.getsockname()[1] for s, sock in socks.items()}
        for service, sock in socks.items():
            provider = TracerProvider(resource=Resource.create({"service.name": service}))
            provider.add_span_processor(_CanonicalSpans(service, self.recorder))
            self._providers.append(provider)
            tracer = provider.get_tracer("lab")
            app: FastAPI
            if service == "payments":
                app = create_payments(self.recorder, self.model)
            elif service == "orders":
                app = create_orders(
                    self.recorder, self.model, self._client("payments", provider), tracer
                )
            else:
                app = create_gateway(self.recorder, self.model, self._client("orders", provider))
            FastAPIInstrumentor.instrument_app(
                app,
                tracer_provider=provider,
                excluded_urls="health,metrics",
                exclude_spans=["receive", "send"],
            )
            server = _Server(uvicorn.Config(app, log_level="error", lifespan="off"))
            self._servers.append(server)
            self._tasks.append(asyncio.create_task(server.serve(sockets=[sock])))
        deadline = time.monotonic() + 10
        while not all(s.started for s in self._servers):
            if time.monotonic() > deadline:
                raise RuntimeError("lab services did not become ready")
            await asyncio.sleep(0.02)
        return self

    async def __aexit__(self, *exc: object) -> None:
        for s in self._servers:
            s.should_exit = True
        await asyncio.gather(*self._tasks, return_exceptions=True)
        for c in self._clients:
            await c.aclose()
        for p in self._providers:
            p.shutdown()
