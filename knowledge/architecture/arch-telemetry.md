---
doc_id: arch-telemetry
revision: 1
status: approved
services: [gateway, orders, payments]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-architecture
---
# Telemetry conventions

## Metric semantics
Counters and histogram buckets are cumulative. Percentiles are estimated from bucket increases over
a window and must not be averaged across instances.

## Simulated stages
Pool wait and query duration come from a laboratory simulation. They are not measurements of a
real database.
