---
doc_id: runbook-latency-triage
revision: 2
status: approved
services: [gateway, orders, payments]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Request latency triage

## Symptoms
p95 latency is above its usual range for several consecutive windows.

## Evidence to inspect
Break the request into stages: queue delay, pool wait, query duration and dependency calls. The
stage that grew by a similar amount as total latency is the best lead.

## Alternative explanations
Higher traffic, a slow dependency, slow storage or a recent release can all look the same at the
entry point. An upstream service inherits latency from everything below it.

## Next diagnostic checks
Start at the most downstream service that is abnormal and move up only if it is healthy.
