"""Order service: queue -> validate -> simulated pool + query -> payments."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from typing import Any

import httpx
from fastapi import FastAPI, Response
from opentelemetry.trace import StatusCode, Tracer
from pydantic import BaseModel, Field

from lab.shared.behavior import LabModel
from lab.shared.http import base_app, trace_id
from lab.shared.recorder import Recorder


class OrderIn(BaseModel):
    item: str = Field(max_length=64)
    quantity: int = Field(ge=1, le=100)


def create_orders(
    rec: Recorder, model: LabModel, payments: httpx.AsyncClient, tracer: Tracer
) -> FastAPI:
    m = rec.services["orders"]
    app = base_app("orders", m)
    store: deque[dict[str, Any]] = deque(maxlen=1000)

    def error(code: str, message: str, **kw: Any) -> None:
        rec.log("orders", time.time(), "ERROR", code, message, trace_id(), **kw)

    async def process(order: OrderIn, now: float) -> int:
        plan = model.order_plan(now)
        await asyncio.sleep(plan.queue_delay)
        m.observe_stage("queue_delay_seconds", plan.queue_delay)
        if plan.invalid:
            error(
                "ORDER_VALIDATION_ERROR",
                "Order rejected: unexpected value for field quantity",
                route="/orders",
            )
            return 500
        with tracer.start_as_current_span("db.pool.wait") as span:
            await asyncio.sleep(plan.pool_wait)
            if plan.pool_timeout:
                span.set_status(StatusCode.ERROR)
        m.observe_stage("db_pool_wait_seconds", plan.pool_wait)
        if plan.pool_timeout:
            error(
                "POOL_WAIT_TIMEOUT",
                "Timed out while waiting for the simulated connection pool",
                route="/orders",
            )
            return 503
        with tracer.start_as_current_span("db.query"):
            await asyncio.sleep(plan.query)
            store.append(order.model_dump())
        m.observe_stage("db_query_duration_seconds", plan.query)
        if plan.query > 0.5:
            rec.log(
                "orders",
                time.time(),
                "WARN",
                "SLOW_QUERY",
                f"Simulated statement took {plan.query * 1000:.0f} ms",
                trace_id(),
                route="/orders",
            )
        t0 = time.time()
        try:
            status = (await payments.post("/authorize")).status_code
        except httpx.TimeoutException:
            status = 504
        m.observe_dependency(status, time.time() - t0)
        if status != 200:
            error(
                "DEPENDENCY_ERROR",
                f"payments responded with status {status}",
                dependency="payments",
                status=status,
            )
            return 502
        return 200

    @app.post("/orders")
    async def create(order: OrderIn, response: Response) -> dict[str, int]:
        t0 = time.time()
        status = await process(order, t0)
        dur = time.time() - t0
        m.observe_request(status, dur)
        rec.log(
            "orders",
            time.time(),
            "INFO",
            "REQUEST_COMPLETED",
            f"POST /orders completed {status}",
            trace_id(),
            status=status,
            duration_ms=round(dur * 1000),
        )
        response.status_code = status
        return {"status": status}

    return app
