# Architecture

```mermaid
flowchart LR
  subgraph Sources
    R[Recorded run<br/>manifest + files]
    P[Prometheus<br/>read-only, optional]
  end
  R --> I[Ingestion<br/>validate, redact, dedupe]
  P --> L[Live monitor] --> I
  I --> DB[(SQLite WAL)]
  DB --> D[Features and rules] --> G[Incident grouping] --> DB
  K[Approved runbooks] --> X[BM25 + dense index]
  subgraph Worker[One worker, durable queue]
    C[Collect] --> T[Retrieve] --> N[Plan] --> E[Run tools]
    E --> N
    E --> H[Hypothesise] --> V[Verify] --> W[Draft report] --> Q[Wait for review]
  end
  DB --> Worker
  X --> T
  O[Ollama, optional] -. plans and proposals .-> N
  O -.-> H
  Q --> A[FastAPI + React]
  DB --> A
```

One process holds the API, the worker and the optional live monitor. Everything shares one SQLite
file; workflow checkpoints live in a second one.

## Rules the code follows

1. **As-of queries.** Every read takes a cutoff. A record counts only if it was *observed* by then,
   not merely if its event time is earlier. Tests check that later data cannot change an old result.
2. **Evidence is stored before it is used.** Tools write immutable records with IDs. Reports cite
   IDs, and a claim without a resolvable, in-scope observation is not reported as supported.
3. **The model proposes, rules decide.** `configs/evidence_policy.yaml` lists the observations each
   cause needs, what corroborates it and what contradicts it. The verifier may also add a
   cause the model missed; the report marks who proposed it.
4. **Always a result.** Without a model, or after a timeout, invalid output or spent budget, the
   fixed playbook finishes the investigation and the report says so.
5. **People decide.** Drafts wait for a review. Reviews are versioned and audited.

## Packages

| Package | Role |
|---|---|
| `ingestion` | Manifests, validation, redaction, log templates, Prometheus adapter, live monitor |
| `telemetry` | As-of repository for metrics, logs, traces, quality |
| `detection`, `incidents` | Windows, detectors, persistence, grouping, lifecycle |
| `knowledge` | Front matter, chunking, embeddings, hybrid search, atomic index activation |
| `tools`, `verification`, `reports` | Read-only tools, evidence ledger, policy, rendering, review |
| `agent`, `jobs` | Steps, LangGraph wiring, model adapter, queue with leases, worker |
| `api`, `cli`, `operations` | HTTP, commands, backup, retention, deletion |
| `lab`, `evaluation` | Not imported by the runtime (only by CLI commands); hold ground truth |

## Extension points

- **Another domain:** a folder with `services.yaml`, `detection.yaml`, `agent.yaml`,
  `evidence_policy.yaml` and `retrieval.yaml`; see `configs/isp`. New metrics also need an entry in
  `schemas/telemetry.py` and a signal in `telemetry/repository.py`.
- **Another metric source:** an object with `samples(end, seconds)` (see `PrometheusClient`).
- **Another model:** change `OLLAMA_MODEL`, or implement `Provider.generate`.

Decisions and their reasons are in [adr/](adr/).
