# 8. Telemetry and guidance are stored and cited apart

**Decision.** Telemetry is queried by service and time. Runbooks are searched by meaning. Observations get `E` IDs and
documents `D` IDs, and only `E` records can support a cause.

Reviewed reports enter the knowledge base only when an engineer edits and publishes a postmortem.

**Why.** A runbook that says "slow queries cause latency" is no proof that they did this time. Feeding unreviewed reports
back would let the system confirm its own mistakes.

**Cost.** Two kinds of retrieval to maintain, and one extra manual step before lessons are searchable.
