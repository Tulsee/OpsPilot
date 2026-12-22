---
doc_id: runbook-queueing
revision: 1
status: approved
services: [orders, gateway]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Request queueing under load

## Symptoms
Queue delay grows when arrivals exceed processing capacity. Latency rises, request rate is clearly
above normal, and errors may stay low.

## Evidence to inspect
Compare http_request_rate with its baseline and check queue_delay. Confirm that pool wait, query
duration and dependency latency did not rise first.

## Alternative explanations
Retry storms increase measured traffic. A slow dependency lowers capacity, so queues can grow
without any increase in demand.

## Next diagnostic checks
Compare current arrivals with the measured capacity. Look for one client or route that dominates.
