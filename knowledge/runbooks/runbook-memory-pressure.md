---
doc_id: runbook-memory-pressure
revision: 1
status: approved
services: [gateway, orders, payments]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Process memory growth

## Symptoms
Resident memory climbs steadily and latency becomes irregular.

## Evidence to inspect
Compare process_resident_memory over several hours, not minutes.

## Alternative explanations
Cache warm-up after a restart looks like a leak for the first interval.

## Next diagnostic checks
Request a memory profile from the owning team.
