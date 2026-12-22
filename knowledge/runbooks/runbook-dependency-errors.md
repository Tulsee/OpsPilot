---
doc_id: runbook-dependency-errors
revision: 1
status: approved
services: [gateway, orders, payments]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Failing downstream dependency

## Symptoms
Callers log DEPENDENCY_ERROR or UPSTREAM_ERROR and return HTTP_502. The dependency itself reports
HTTP_503 or AUTHORIZATION_UNAVAILABLE.

## Evidence to inspect
Compare the dependency's own error rate with dependency_error_rate at the caller. Follow one
failing trace from the entry point to the first span with an error status.

## Alternative explanations
The caller may send invalid requests after a release, or a timeout may be reported as an error.

## Next diagnostic checks
Confirm where in the call chain errors start. Review the dependency's status and quota metrics.
