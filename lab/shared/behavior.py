"""Shared latency/error model for the live lab and the virtual-time simulator.

Everything here is a simulation: "pool wait" and "query" are bounded delays, not a real database.
"""

from __future__ import annotations

import random
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

MAX_DELAY_S = 2.5
MAX_PROBABILITY = 0.9
MAX_DURATION_S = 600
POOL_TIMEOUT_S = 2.0
DEFAULT_CAPACITY_RPS = 6.0

DELAY_MODES = {"payment_delay", "pool_wait", "query_delay"}
PROBABILITY_MODES = {"payment_error", "order_validation"}


@dataclass(frozen=True)
class Fault:
    mode: str
    start: float
    end: float
    amount: float

    def __post_init__(self) -> None:
        if self.mode in DELAY_MODES:
            cap = MAX_DELAY_S
        elif self.mode in PROBABILITY_MODES:
            cap = MAX_PROBABILITY
        else:
            raise ValueError("unsupported lab fault mode")
        if not 0 < self.amount <= cap:
            raise ValueError(f"amount must be in (0, {cap}]")
        if not 0 < self.end - self.start <= MAX_DURATION_S:
            raise ValueError("duration out of bounds")


@dataclass
class FaultController:
    """Opt-in faults that expire by themselves. Counts how often each one took effect."""

    faults: list[Fault]
    hits: dict[str, int] = field(default_factory=dict)

    def active(self, mode: str, now: float) -> Fault | None:
        for f in self.faults:
            if f.mode == mode and f.start <= now < f.end:
                return f
        return None

    def apply(self, mode: str, now: float) -> float:
        f = self.active(mode, now)
        if f is None:
            return 0.0
        self.hits[mode] = self.hits.get(mode, 0) + 1
        return f.amount


@dataclass(frozen=True)
class OrderPlan:
    queue_delay: float
    invalid: bool
    pool_wait: float
    pool_timeout: bool
    query: float


@dataclass(frozen=True)
class PaymentPlan:
    latency: float
    error: bool


class LabModel:
    def __init__(
        self,
        rng: random.Random,
        controller: FaultController,
        capacity_rps: float = DEFAULT_CAPACITY_RPS,
    ) -> None:
        self.rng, self.controller, self.capacity = rng, controller, capacity_rps
        self._arrivals: deque[float] = deque()

    def _lognorm(self, median: float, sigma: float = 0.35) -> float:
        return median * self.rng.lognormvariate(0, sigma)

    def order_plan(self, now: float) -> OrderPlan:
        self._arrivals.append(now)
        while self._arrivals and self._arrivals[0] < now - 10:
            self._arrivals.popleft()
        overload = max(0.0, len(self._arrivals) / 10 - self.capacity)
        queue = self._lognorm(0.003) + min(1.8, overload * 0.35) * self.rng.uniform(0.7, 1.3)
        invalid = self.rng.random() < self.controller.apply("order_validation", now)
        pool = self._lognorm(0.006)
        if extra := self.controller.apply("pool_wait", now):
            pool += extra * self.rng.uniform(0.5, 1.5)
        query = self._lognorm(0.015)
        if extra := self.controller.apply("query_delay", now):
            query += extra * self.rng.uniform(0.6, 1.4)
            # slow statements hold connections, so acquisition wait rises somewhat too
            pool += extra * self.rng.uniform(0.05, 0.3)
        timeout = pool >= POOL_TIMEOUT_S
        return OrderPlan(queue, invalid, min(pool, POOL_TIMEOUT_S), timeout, query)

    def payment_plan(self, now: float) -> PaymentPlan:
        latency = self._lognorm(0.045)
        if extra := self.controller.apply("payment_delay", now):
            latency += extra * self.rng.uniform(0.6, 1.4)
        p = max(0.002, self.controller.apply("payment_error", now))
        return PaymentPlan(latency, self.rng.random() < p)

    def overhead(self) -> float:
        return self._lognorm(0.004)


Clock = Callable[[], float]
