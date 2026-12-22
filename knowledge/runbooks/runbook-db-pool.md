---
doc_id: runbook-db-pool
revision: 3
status: approved
services: [orders]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Storage connection-pool wait

## Symptoms
Pool acquisition wait may rise together with request latency. Requests that cannot obtain a
connection in time fail with POOL_WAIT_TIMEOUT and return HTTP_503.
This pattern alone does not establish the cause of the wait.

## Evidence to inspect
Compare db_pool_wait, db_query duration, request volume and transaction duration if available.
Inspect related spans named db.pool.wait and check whether they dominate the slow requests.

## Alternative explanations
Slow queries can hold connections longer; high traffic can raise pool contention without a
software regression. A leaked connection looks the same from the outside.

## Next diagnostic checks
Review read-only pool metrics and transaction timing. Compare the configured pool size with peak
concurrent requests. If evidence is unavailable, request an engineer review.
