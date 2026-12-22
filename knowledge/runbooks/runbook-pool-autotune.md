---
doc_id: runbook-pool-autotune
revision: 1
status: approved
services: [orders]
valid_from: 2027-06-01T00:00:00Z
valid_until: null
published_at: 2027-06-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Automatic pool sizing

## Symptoms
POOL_WAIT_TIMEOUT after the pool auto-tuner is enabled.

## Evidence to inspect
Compare the tuner decision log with pool acquisition wait.

## Alternative explanations
The tuner may be disabled in this environment.

## Next diagnostic checks
Review tuner settings.
