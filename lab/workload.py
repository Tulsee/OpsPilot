"""Finite, seeded workload. Targets are fixed demo services, never arbitrary URLs."""

from __future__ import annotations

import asyncio
import math
import random
import time
from collections.abc import Iterator

import httpx

MAX_RATE = 12.0
MAX_REQUESTS = 20_000
MAX_CONCURRENCY = 5


def arrivals(
    rng: random.Random,
    start: float,
    end: float,
    base_rate: float,
    pattern: str = "steady",
    burst: tuple[float, float, float] | None = None,
) -> Iterator[float]:
    """Yield arrival times. ``burst`` is (start, end, rate)."""
    t, n = start, 0
    while n < MAX_REQUESTS:
        rate = base_rate
        if pattern == "periodic":
            rate *= 1 + 0.3 * math.sin((t - start) / 60)
        if burst and burst[0] <= t < burst[1]:
            rate = burst[2]
        rate = min(MAX_RATE, max(0.1, rate))
        t += (0.4 + 0.6 * rng.expovariate(1.0)) / rate
        if t >= end:
            return
        n += 1
        yield t


async def drive(gateway_port: int, times: list[float], rng: random.Random) -> list[int]:
    """Send one fake order per arrival time with bounded concurrency."""
    gate = asyncio.Semaphore(MAX_CONCURRENCY)
    statuses: list[int] = []
    async with httpx.AsyncClient(timeout=10) as client:

        async def one(at: float) -> None:
            await asyncio.sleep(max(0, at - time.time()))
            body = {"item": f"demo-{rng.randint(1, 50)}", "quantity": rng.randint(1, 5)}
            async with gate:
                r = await client.post(f"http://127.0.0.1:{gateway_port}/orders", json=body)
            statuses.append(r.status_code)

        await asyncio.gather(*(one(t) for t in times))
    return statuses
