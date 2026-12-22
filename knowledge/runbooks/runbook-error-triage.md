---
doc_id: runbook-error-triage
revision: 1
status: approved
services: [gateway, orders, payments]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Error-rate triage

## Symptoms
The share of 5xx responses rises above the service threshold with enough requests to be meaningful.

## Evidence to inspect
Group errors by event code and by the first failing span. HTTP_500 usually starts in the service
itself; HTTP_502 and HTTP_504 usually point to a dependency; HTTP_503 means refused or unavailable.

## Alternative explanations
Low request volume can produce a high ratio from a handful of failures.

## Next diagnostic checks
Check which service produced the first error and whether a change event precedes the onset.
