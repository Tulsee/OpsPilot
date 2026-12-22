---
doc_id: runbook-trace-reading
revision: 1
status: approved
services: [gateway, orders, payments]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Reading a request trace

## Symptoms
Use a trace when several stages could explain the same slow request.

## Evidence to inspect
Follow the longest child span at each level. Compare a slow trace with an ordinary one from the
same interval. Overlapping child spans cannot simply be added together.

## Alternative explanations
Sampling can hide the failing request. A missing parent span means the trace is incomplete.

## Next diagnostic checks
Record trace IDs in the report so that a reviewer can open the same evidence.
