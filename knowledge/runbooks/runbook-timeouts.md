---
doc_id: runbook-timeouts
revision: 1
status: approved
services: [gateway, orders]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Timeouts between services

## Symptoms
HTTP_504 or a timeout exception appears at the caller after a fixed duration.

## Evidence to inspect
Check whether caller latency clusters at the configured timeout and whether the dependency
eventually finished the work.

## Alternative explanations
A timeout budget shorter than normal dependency latency fails healthy requests.

## Next diagnostic checks
Compare configured timeouts along the call chain. The outer timeout should exceed the inner one.
