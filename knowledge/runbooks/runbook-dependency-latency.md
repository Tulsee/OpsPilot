---
doc_id: runbook-dependency-latency
revision: 1
status: approved
services: [gateway, orders, payments]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Slow downstream dependency

## Symptoms
A caller becomes slow while its own processing stages stay near baseline. The dependency's own p95
latency and the caller's dependency latency rise together.

## Evidence to inspect
Compare dependency_p95_latency at the caller with http_p95_latency at the dependency. Look for a
long client span such as "call payments" that covers most of the request.

## Alternative explanations
Network delay between services, retries at the caller, or a caller-side connection limit can
raise the client view without raising the dependency's own latency.

## Next diagnostic checks
Check the dependency's health and saturation metrics and confirm which stage dominates the trace.
