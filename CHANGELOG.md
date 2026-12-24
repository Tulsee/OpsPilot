# Changelog

## Unreleased

- The incident page lists the failing and slow endpoints of the affected services.
- Failing calls to services outside the catalog, such as a payment provider, are now part of an investigation.
- Guide and ready-made files for connecting a Node.js or FastAPI project. One file measures all requests, database
  queries and outgoing calls without changes to the code.
- The API page at `/docs` works again: its files are now part of the frontend build instead of coming from a CDN.
  `/redoc` is gone.

## 1.0.0

First complete release.

- Three-service lab with eleven fault scenarios, simulated and live.
- Validated and redacted ingestion of recorded runs, and live metrics from Prometheus.
- Rule, median/MAD and Isolation Forest detectors; incidents with acknowledge, resolve, merge, split and confirmed cause.
- Runbook search (lexical, dense, hybrid, reranked) with revisions and validity dates.
- Read-only tools, checkpointed investigations with a local model or a fixed playbook, evidence gate, human review and
  postmortem publishing.
- Dashboard, command line, metrics, backup, restore, retention and deletion.
- Held-out benchmark with raw predictions, ablations, a repeat run and a paper draft.
