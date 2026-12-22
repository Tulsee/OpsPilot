---
doc_id: runbook-healthy-burst
revision: 1
status: approved
services: [gateway, orders, payments]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Traffic burst within capacity

## Symptoms
Request rate doubles while latency and error rate remain within their normal range.

## Evidence to inspect
Confirm that queue delay stays near baseline and that no dependency degrades.

## Alternative explanations
The early part of an overload looks identical, so keep watching for a few windows.

## Next diagnostic checks
No diagnosis is needed while service levels hold. Note the peak rate for capacity planning.
