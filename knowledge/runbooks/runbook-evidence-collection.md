---
doc_id: runbook-evidence-collection
revision: 1
status: approved
services: [gateway, orders, payments]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-runbook
---
# Collecting incident evidence

## Symptoms
Use this procedure when an investigation cannot separate two or more explanations.

## Evidence to inspect
Record the interval, affected services, sample counts and missing streams. Capture one failing and
one normal trace.

## Alternative explanations
Similar symptoms can come from different mechanisms, so list what was not observed.

## Next diagnostic checks
State which measurement would separate the remaining explanations and ask for it explicitly.
