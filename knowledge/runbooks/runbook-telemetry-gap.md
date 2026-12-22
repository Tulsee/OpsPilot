---
doc_id: runbook-telemetry-gap
revision: 2
status: approved
services: [gateway, orders, payments]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Missing or stale metrics

## Symptoms
Expected metric streams stop or become stale. Dashboards show gaps rather than zeros.

## Evidence to inspect
Check data freshness, the list of missing streams and whether logs from the same service continue.
Logs that continue suggest a collection problem rather than a stopped service.

## Alternative explanations
The process may have stopped, a scrape target may have changed, or the network path to the
collector may be broken.

## Next diagnostic checks
Review scrape and adapter status. Treat service health as unknown until data returns; a missing
series is not a zero.
