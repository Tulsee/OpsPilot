---
doc_id: runbook-db-pool
revision: 2
status: approved
services: [orders]
valid_from: 2026-03-01T00:00:00Z
valid_until: 2026-10-01T00:00:00Z
published_at: 2026-03-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Storage connection-pool wait (superseded)

## Symptoms
POOL_WAIT_TIMEOUT appears in the orders log.

## Evidence to inspect
Look at pool acquisition wait only.

## Alternative explanations
None listed in this revision.

## Next diagnostic checks
Assume the pool is undersized. This guidance was withdrawn because it ignored query duration.
