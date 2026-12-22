---
doc_id: runbook-payment-limits
revision: 1
status: approved
services: [payments]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Payment provider rate limits

## Symptoms
The mock authorization backend refuses calls after a quota is reached and payments reports
AUTHORIZATION_UNAVAILABLE.

## Evidence to inspect
Compare authorization volume with the documented quota and check when refusals started.

## Alternative explanations
A backend outage produces the same code at any volume.

## Next diagnostic checks
Review the quota dashboard with the payments owner.
