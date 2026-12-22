# 4. Benchmark sessions come from a virtual-time simulator

**Decision.** The live FastAPI lab and a virtual-time simulator share one behaviour model. The
benchmark corpus uses the simulator.

**Why.** Recording it live would take about twelve hours. Simulation is reproducible from a seed.

**Cost.** The data is cleaner than real telemetry, and the pool and query stages are simulated.
