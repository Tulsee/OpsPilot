---
doc_id: runbook-slow-query
revision: 2
status: approved
services: [orders]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Slow storage statements

## Symptoms
Statement duration rises and SLOW_QUERY warnings appear. Orders latency follows, and pool wait may
rise as a side effect because each statement keeps its connection for longer.

## Evidence to inspect
Inspect db_query duration and db.query spans. Compare the size of the query increase with the size
of the pool wait increase over the same interval.

## Alternative explanations
Lock contention, a missing index after a schema change, or a larger result set. Pure pool
exhaustion shows long waits with normal statement duration.

## Next diagnostic checks
Review read-only statement statistics and recent schema or data-volume changes. Do not terminate
sessions from this runbook.
