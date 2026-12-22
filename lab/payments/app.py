"""Mock payment authorisation. No real payment provider is ever contacted."""

from __future__ import annotations

import asyncio
import time

from fastapi import FastAPI, Response

from lab.shared.behavior import LabModel
from lab.shared.http import base_app, trace_id
from lab.shared.recorder import Recorder


def create_payments(rec: Recorder, model: LabModel) -> FastAPI:
    m = rec.services["payments"]
    app = base_app("payments", m)

    @app.post("/authorize")
    async def authorize(response: Response) -> dict[str, bool]:
        t0 = time.time()
        plan = model.payment_plan(t0)
        await asyncio.sleep(plan.latency)
        now = time.time()
        status = 503 if plan.error else 200
        if plan.error:
            rec.log(
                "payments",
                now,
                "ERROR",
                "AUTHORIZATION_UNAVAILABLE",
                "Mock authorization backend returned unavailable",
                trace_id(),
                route="/authorize",
            )
        m.observe_request(status, now - t0)
        rec.log(
            "payments",
            now,
            "INFO",
            "REQUEST_COMPLETED",
            f"POST /authorize completed {status}",
            trace_id(),
            status=status,
            duration_ms=round((now - t0) * 1000),
        )
        response.status_code = status
        return {"authorized": not plan.error}

    return app
