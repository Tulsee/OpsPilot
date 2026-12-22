"""Virtual-time execution of the gateway -> orders -> payments request path."""

from __future__ import annotations

import random
from collections.abc import Callable, Iterable

from lab.shared.behavior import LabModel
from lab.shared.recorder import Recorder

Event = tuple[float, int, Callable[[], None]]


class VirtualLab:
    def __init__(self, rec: Recorder, model: LabModel, rng: random.Random, trace_rate: float):
        self.rec, self.model, self.rng, self.trace_rate = rec, model, rng, trace_rate
        self.events: list[Event] = []

    def _at(self, t: float, fn: Callable[[], None]) -> None:
        self.events.append((t, len(self.events), fn))

    def _hex(self, n: int) -> str:
        return f"{self.rng.getrandbits(n * 4):0{n}x}"

    def request(self, t0: float) -> None:
        rec, trace = self.rec, self._hex(32)
        sampled = self.rng.random() < self.trace_rate
        ids = {k: self._hex(16) for k in ("g", "gc", "o", "pool", "query", "oc", "p")}
        g, o, p = (rec.services[s] for s in ("gateway", "orders", "payments"))

        def span(*a, **kw):  # type: ignore[no-untyped-def]
            if sampled:
                self._at(a[6], lambda: rec.span(*a, **kw))

        def log(service, at, sev, code, msg, **kw):  # type: ignore[no-untyped-def]
            self._at(at, lambda: rec.log(service, at, sev, code, msg, trace, **kw))

        o0 = t0 + self.model.overhead()
        plan = self.model.order_plan(o0)
        t = o0 + plan.queue_delay
        status = 200
        self._at(t, lambda: o.observe_stage("queue_delay_seconds", plan.queue_delay))
        if plan.invalid:
            status = 500
            log(
                "orders",
                t,
                "ERROR",
                "ORDER_VALIDATION_ERROR",
                "Order rejected: unexpected value for field quantity",
                route="/orders",
            )
        else:
            w0, t = t, t + plan.pool_wait
            w1 = t
            self._at(w1, lambda: o.observe_stage("db_pool_wait_seconds", plan.pool_wait))
            span(
                "orders",
                trace,
                ids["pool"],
                ids["o"],
                "db.pool.wait",
                w0,
                w1,
                not plan.pool_timeout,
                simulated="true",
            )
            if plan.pool_timeout:
                status = 503
                log(
                    "orders",
                    t,
                    "ERROR",
                    "POOL_WAIT_TIMEOUT",
                    "Timed out while waiting for the simulated connection pool",
                    route="/orders",
                )
            else:
                q0, t = t, t + plan.query
                q1 = t
                self._at(q1, lambda: o.observe_stage("db_query_duration_seconds", plan.query))
                span("orders", trace, ids["query"], ids["o"], "db.query", q0, q1, simulated="true")
                if plan.query > 0.5:
                    log(
                        "orders",
                        t,
                        "WARN",
                        "SLOW_QUERY",
                        f"Simulated statement took {plan.query * 1000:.0f} ms",
                        route="/orders",
                    )
                t, status = self._payment(t, trace, ids, span, log, p, o)
        o1 = t + self.model.overhead()
        dur = o1 - o0
        self._at(o1, lambda: o.observe_request(status, dur))
        span(
            "orders",
            trace,
            ids["o"],
            ids["gc"],
            "POST /orders",
            o0,
            o1,
            status < 500,
            status=status,
            route="/orders",
        )
        log(
            "orders",
            o1,
            "INFO",
            "REQUEST_COMPLETED",
            f"POST /orders completed {status}",
            status=status,
            duration_ms=round(dur * 1000),
        )
        g1 = o1 + self.model.overhead()
        gstatus = 200 if status == 200 else 502
        self._at(o1, lambda: g.observe_dependency(status, o1 - t0))
        self._at(g1, lambda: g.observe_request(gstatus, g1 - t0))
        span(
            "gateway",
            trace,
            ids["gc"],
            ids["g"],
            "call orders",
            o0,
            o1,
            status < 500,
            dependency="orders",
            status=status,
        )
        span(
            "gateway",
            trace,
            ids["g"],
            None,
            "POST /orders",
            t0,
            g1,
            gstatus < 500,
            status=gstatus,
            route="/orders",
        )
        if gstatus != 200:
            log(
                "gateway",
                g1,
                "ERROR",
                "UPSTREAM_ERROR",
                f"orders returned {status}",
                dependency="orders",
                status=status,
            )
        log(
            "gateway",
            g1,
            "INFO",
            "REQUEST_COMPLETED",
            f"POST /orders completed {gstatus}",
            status=gstatus,
            duration_ms=round((g1 - t0) * 1000),
        )

    def _payment(self, t, trace, ids, span, log, p, o):  # type: ignore[no-untyped-def]
        p0 = t + 0.002
        plan = self.model.payment_plan(p0)
        p1 = p0 + plan.latency
        pstatus = 503 if plan.error else 200
        self._at(p1, lambda: p.observe_request(pstatus, plan.latency))
        span(
            "payments",
            trace,
            ids["p"],
            ids["oc"],
            "POST /authorize",
            p0,
            p1,
            not plan.error,
            status=pstatus,
            route="/authorize",
        )
        if plan.error:
            log(
                "payments",
                p1,
                "ERROR",
                "AUTHORIZATION_UNAVAILABLE",
                "Mock authorization backend returned unavailable",
                route="/authorize",
            )
        log(
            "payments",
            p1,
            "INFO",
            "REQUEST_COMPLETED",
            f"POST /authorize completed {pstatus}",
            status=pstatus,
            duration_ms=round(plan.latency * 1000),
        )
        end = p1 + 0.002
        self._at(end, lambda: o.observe_dependency(pstatus, end - t))
        span(
            "orders",
            trace,
            ids["oc"],
            ids["o"],
            "call payments",
            t,
            end,
            not plan.error,
            dependency="payments",
            status=pstatus,
        )
        if plan.error:
            log(
                "orders",
                end,
                "ERROR",
                "DEPENDENCY_ERROR",
                "payments responded with status 503",
                dependency="payments",
                status=503,
            )
        return end, (502 if plan.error else 200)

    def run(self, times: Iterable[float], scrapes: Iterable[tuple[float, set[str]]]) -> None:
        for t in times:
            self.request(t)
        for at, skip in scrapes:
            self._at(at, lambda at=at, skip=skip: self.rec.scrape(at, skip))  # type: ignore[misc]
        for _, _, fn in sorted(self.events, key=lambda e: e[:2]):
            fn()
