---
doc_id: runbook-retry-amplification
revision: 1
status: approved
services: [gateway, orders]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Retry amplification

## Symptoms
Downstream request rate grows faster than entry traffic while error rate is elevated.

## Evidence to inspect
Compare request rate at the caller with request rate at the dependency for the same interval.

## Alternative explanations
A fan-out feature or batch client can also multiply downstream calls.

## Next diagnostic checks
Review the documented retry policy and look for repeated trace IDs with several client spans.
