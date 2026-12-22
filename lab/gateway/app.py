"""Entry point: forwards orders to the orders service."""

from __future__ import annotations

import time

import httpx
from fastapi import FastAPI, Response

from lab.orders.app import OrderIn
from lab.shared.behavior import LabModel
from lab.shared.http import base_app, trace_id
from lab.shared.recorder import Recorder


def create_gateway(rec: Recorder, model: LabModel, orders: httpx.AsyncClient) -> FastAPI:
    m = rec.services["gateway"]
    app = base_app("gateway", m)

    @app.post("/orders")
    async def forward(order: OrderIn, response: Response) -> dict[str, int]:
        t0 = time.time()
        try:
            upstream = (await orders.post("/orders", json=order.model_dump())).status_code
        except httpx.TimeoutException:
            upstream = 504
        m.observe_dependency(upstream, time.time() - t0)
        status = 200 if upstream == 200 else 502
        if status != 200:
            rec.log(
                "gateway",
                time.time(),
                "ERROR",
                "UPSTREAM_ERROR",
                f"orders returned {upstream}",
                trace_id(),
                dependency="orders",
                status=upstream,
            )
        dur = time.time() - t0
        m.observe_request(status, dur)
        rec.log(
            "gateway",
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
