# Incident lab

Three FastAPI services (`gateway` -> `orders` -> `payments`) with seeded traffic and finite,
pre-defined faults. The database pool and query stages of `orders` are simulated and marked so in
the telemetry. Nothing here touches other systems.

```
uv run python -m lab.runner serve                              # live services on 8101-8103
uv run python -m lab.runner live --scenario S03 --seed 7       # record a live session (real time)
uv run python -m lab.runner simulate --scenario S03 --seed 7   # the same behaviour in virtual time
uv run python -m lab.isp --scenario saturation                 # synthetic network links
```

| ID | What happens | Expected result |
|---|---|---|
| S00 | Healthy traffic | No anomaly |
| S01 | Payments answers slowly | Payment latency |
| S02 | Payments returns errors | Payment errors |
| S03 | Orders waits for pool connections | Pool contention |
| S04 | Orders runs slow queries | Query latency |
| S05 | Orders fails after a release | Application regression |
| S06 | More traffic than orders can handle | Queueing |
| S07 | Metrics of orders stop | Telemetry missing, health unknown |
| S08 | Traffic burst within capacity | No anomaly |
| S09 | Slow payments and pool contention together | Both causes, or one of them supported |
| S10 | Slow queries, but the storage signals are hidden | Insufficient or ambiguous evidence |

Ground truth goes to `<out>/truth/`, away from the telemetry. The runtime never reads it, and run IDs
do not reveal the scenario.
