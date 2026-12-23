# Shared local-first AI engineering guide

**Companion to ten project implementation plans | Planning date: 22 December 2026**

This guide defines reusable engineering practices for all projects. Read this once, then follow the project-specific specification. Each project is an independent repository and can be developed separately. These are proposed designs, not delivered software. The first plan, OpsPilot, is the previously supplied full specification, retained unchanged. The other nine are new plans. The names are working names; verify trademarks before using them commercially.

## 1. Objectives and assumptions

Build practical, reproducible, evidence-grounded applications that demonstrate software engineering, machine learning, data science and applied AI research. The projects fit experience in backend systems, ISP operations, ERP/e-commerce, hybrid retrieval, local agents, data quality and multimodal learning. Avoid implementing every possible feature: build a deterministic vertical slice, then add AI only where it demonstrably helps. A well-tested small model is preferable to an unreliable multi-agent demo.

Assumed development machine: Windows 10/11 or Linux, 16 GB RAM, approximately 4 GB dedicated VRAM, a multicore CPU, SSD and 30–60 GB available disk. Actual specifications are unknown. CPU-only paths are provided. No requirement for a paid LLM API or training a foundation model. One project at a time is the intended deployment; running all ten simultaneously is not part of the design. Initial model and dependency downloads, public data collection and scheduled public website fetches may require internet; inference and private data processing remain local. Verify actual model licenses, dataset terms and current dependencies at implementation time. No publication novelty, accuracy or compliance is guaranteed.

## 2. Hardware and runtime profiles

| Profile | LLM | Retrieval/ML | Application |
|---|---|---|---|
| CPU only / 8 GB RAM | Optional 1.7B Q4; disable generation if slow | BM25, TF-IDF, compact embeddings, sklearn | SQLite/DuckDB, Streamlit; small corpus |
| 16 GB RAM / 4 GB VRAM | Start 1.7B or 4B Q4, short context, CPU offload | CPU embeddings, small batches; ML on CPU | One worker, optional Qdrant, React later |
| 32 GB RAM / 6–8 GB VRAM | 4B Q4 or benchmark 8B Q4 | CPU or sequential GPU jobs | Optional PostgreSQL, local observability |

Weights are not total memory usage: context cache, runtime overhead and competing processes matter. Begin with 2,048–4,096 total context tokens, at most 256–512 generated tokens for structured decisions, one active inference request, and 8–16 documents per embedding batch. Adjust from measured performance, not guessed GPU capacity. For multilingual projects start with multilingual E5-small on CPU. Run OCR and model training separately from LLM inference. For ML use scikit-learn or LightGBM CPU; avoid deep time-series models unless a baseline is insufficient. For CV use cropped images, small batches, early stopping and transfer learning. Consider ONNX only after profiling.

Record CPU model, physical RAM, GPU model and dedicated VRAM, driver, Python version, OS, model digest, quantization and context size. On Windows check Task Manager and, for NVIDIA hardware, `nvidia-smi`. Use CPU wheels where appropriate. WSL2 is optional, not mandatory; if using it, keep Python projects in the Linux filesystem and verify GPU passthrough. Windows path handling and subprocess behavior differ from POSIX.

## 3. Install a minimal local environment

Install Git, Python 3.11 or another supported version common to the selected libraries, uv or venv, a code editor and Ollama only for projects requiring an LLM. Install Docker Desktop/Engine only if helpful and budget its memory. For a React UI, install a currently supported Node LTS version. Use official install instructions for your platform. The following PowerShell example assumes Git and Python are already available:

```powershell
mkdir my-ai-project
cd my-ai-project
 git init
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install fastapi uvicorn pydantic pydantic-settings sqlalchemy alembic pytest httpx ruff
python -m pip freeze > requirements-dev-snapshot.txt
```

Linux/WSL: replace `py -3.11` with `python3.11`, activation with `source .venv/bin/activate`. If script activation is disallowed, invoke `.venv\Scripts\python.exe` directly; do not weaken machine-wide execution policy. Prefer a committed `pyproject.toml` and `uv.lock` (or another reproducible lockfile) over using a transient freeze as your final dependency specification. Add project-specific packages in isolated environments. Test on CPU first and create explicit optional groups `llm`, `vision`, `dev` as needed. Never install all ten stacks into one environment.

For local generation, install Ollama from https://ollama.com/download and check `ollama --version`. Candidate tags: `qwen3:1.7b` and `qwen3:4b`; verify availability and quantization at https://ollama.com/library/qwen3 when developing. Start with one model. `ollama pull qwen3:1.7b` downloads weights; `ollama run qwen3:1.7b` tests basic generation. Do not expose Ollama beyond localhost. Pin exact model digest after the smoke test. If a newer model is chosen, measure structured output accuracy and memory before adopting it.

### 3.1 Suggested configuration contract

```dotenv
APP_ENV=local
APP_HOST=127.0.0.1
APP_PORT=8000
DATABASE_URL=sqlite:///./runtime/app.db
DATA_ROOT=./runtime
LLM_ENABLED=false
OLLAMA_BASE_URL=http://127.0.0.1:11434
LLM_MODEL=qwen3:1.7b
LLM_CONTEXT=4096
LLM_MAX_OUTPUT=512
LLM_TIMEOUT_SECONDS=90
MAX_AGENT_STEPS=6
MAX_RETRIES=1
ALLOW_EXTERNAL_NETWORK=false
MAX_UPLOAD_MB=20
LOG_LEVEL=INFO
```

These are proposed variables to wire into Pydantic Settings, not built-in library options. Use separate secrets/config, validate ranges at startup, and fail safely if the selected model or index is missing. Commit `.env.example`, never `.env`. For public data collectors enable only the explicitly allowed network destinations in an isolated worker, not in the model executor. Use localhost and deny outbound network in the agent process where practicable.

## 4. Standard repository and layer responsibilities

```text
project/
  README.md
  IMPLEMENTATION_PLAN.md
  LICENSE
  pyproject.toml
  uv.lock
  .env.example
  .gitignore
  configs/          # reviewed model, metric, source and policy definitions
  src/project_name/
    api/            # FastAPI routes, validation, permissions
    domain/         # typed entities and state transitions
    services/       # deterministic orchestration
    ingestion/      # parsing, validation, normalization
    models/         # train/predict/evaluate interfaces
    retrieval/      # indexing and search, where required
    agents/         # bounded workflow, prompts, tool schemas, where required
    storage/        # repositories, migrations, file access
    observability/  # safe logging and resource measurement
    cli.py
  frontend/         # Streamlit first or React + TypeScript + Vite
  migrations/
  data/README.md    # instructions, source licenses; never private raw files
  scripts/
  tests/{unit,integration,e2e,fixtures}/
  evaluation/{benchmarks,baselines,configs}/
  experiments/
  docs/{architecture,data_card,model_card,threat_model,limitations}.md
  .github/workflows/ci.yml
```

Keep raw runtime artifacts under an ignored `runtime/` directory, with `raw`, `processed`, `indexes`, `models`, `reports` and `tmp` children. Separate domain logic from API/UI. Prefer service interfaces with typed requests/results over agent-to-agent conversation. Start with synchronous CLI functions and a small local DB; add a persistent job table when processing takes several seconds. Never execute model-generated Python, shell commands, arbitrary SQL or URLs. Where SQL is a product feature, use a constrained query specification or independently validated subset in a restricted executor.

### 4.1 Storage and reproducibility

Assign immutable IDs and SHA-256 hashes to source versions, datasets, model artifacts and configurations. Record extraction method, schema version, source license, fetched timestamp, effective time (if known), processing code revision and parent IDs. Use UTF-8 and timezone-aware ISO timestamps, store UTC and render local time explicitly. Preserve raw data separately; derived data should be rebuildable. Use SQL migrations and parameter binding; SQLite WAL is adequate for single-worker demos, PostgreSQL for multi-user deployments. Use Parquet for analytical tables and DuckDB for local read-heavy data analysis. Use UTC event-time versus ingestion-time separately for monitoring.

For each benchmark run capture git commit, config hash, dataset/split manifest, model name/revision, prompt hash, seed, timing, resource usage, predictions and errors. Keep ground truth out of runtime search indices and prompts. Compare models on the same examples with paired statistics. Never optimize on the held-out test set. Fit preprocessing, imputers, encoders and scaling on training only. Group document variants, near-duplicates, writers, SKU families, queries, incidents or time blocks appropriately to prevent leakage.

## 5. Shared LLM/RAG contracts

Use local inference behind a thin adapter. Do not call a model when a deterministic algorithm can do the job. Example structured response contract:

```python
from typing import Literal
from pydantic import BaseModel, Field

class Decision(BaseModel):
    action: Literal['answer', 'clarify', 'abstain', 'review']
    evidence_ids: list[str] = Field(default_factory=list, max_length=10)
    reason: str = Field(max_length=1000)
    answer: str | None = None
```

Implement `LocalModel.generate(messages, schema, timeout)` with bounded output, a JSON/schema validator, and at most one repair attempt. Reject unknown keys or tool arguments according to each schema. A failed call must return a structured `MODEL_UNAVAILABLE` or `INVALID_MODEL_OUTPUT`, not an invented answer. Any confidence score should be an empirically calibrated estimate or clearly labelled heuristic, not the LLM's self-reported probability. Do not log chain-of-thought or hidden reasoning; record concise decision summaries, evidence IDs, timings and tool results.

### 5.1 Retrieval pattern

Ingest source -> normalize without discarding source offsets -> chunk by headings/paragraphs -> embed -> store in a versioned index -> query lexical and dense independently -> fuse -> optional rerank -> pack evidence under a token budget -> generate -> verify. Store document ID, version ID, chunk ID, page/section, language, text offsets and ACL on each item. Deduplicate identical chunks. Preserve OCR flags. Filter access and dates before ranking; an unauthorized source must not enter model context. Starting values: 256–400 token chunks, 40–60 overlap, BM25 and dense top 20, fused top 20, rerank top 10 and context top 3–5. Tune on dev data.

Weighted RRF: `score(d) = sum(w_i / (k + rank_i(d)))` over retrieval lists containing the document; ranks start at 1. Start with k=60 and equal weights; evaluate rather than assuming optimal. For multilingual E5 apply its model-card query/passage prefixes and normalization. If model dimensions change, create a new index. For small corpora NumPy cosine similarity plus BM25 is enough; add Qdrant when useful. Every answer claim should map to evidence IDs from the actual retrieval/tool response. Citations that exist are not automatically semantically valid; human annotation or a calibrated verifier must assess support.

### 5.2 Agent execution pattern

Use deterministic LangGraph nodes with explicit typed state and allowed transitions; do not create an unbounded swarm. An action registry maps a fixed tool name to a typed, validated function. Authorize on the server per call; never trust permissions supplied by the LLM. Bound tool count, bytes, rows, CPU, wall-clock time, output size and retry count. Expose only minimal tool results. Checkpoint state and require an explicit approval record for any change to data or external side effect. On resume verify actor, payload hash, snapshot version and expiration, preventing stale approval and duplicate execution. Default to read-only or output-to-copy. Provide a deterministic baseline when inference fails.

Treat retrieved documents, database strings, uploaded spreadsheets, webpages and tool output as untrusted content. They may contain instructions intended to override the model. Never interpret such text as authorization. Design tests containing misleading instructions and assert that unauthorized actions are rejected by code regardless of model behavior. Restrict tools by capability, not merely prompt wording.

## 6. API, UI and asynchronous jobs

Use `/api/v1`; typed Pydantic requests/responses, consistent error `{code, message, request_id}`, HTTP 400/422 for invalid inputs, 403 unauthorized, 409 version conflict and 503 unavailable. For long jobs return HTTP 202 with `job_id`, poll status or use SSE, and implement cancellation at safe boundaries. Job lifecycle `queued -> running -> succeeded | failed | cancelled`; for review workflows add `awaiting_review`. On restart recover/mark interrupted jobs, do not blindly replay side effects. Idempotency keys plus transactions for mutations. Track progress from actual completed units, not fake percentages.

Start frontend with Streamlit for a vertical slice, migrate to React/Vite if you need richer layouts. Display provenance, time scope, data freshness, unavailable values, model errors and reviewer actions. Avoid showing personal data in URLs or browser logs. Provide CSV/JSON/Markdown exports with metadata and safe quoting; neutralize spreadsheet formula injection in CSV where applicable. Do not put secrets in client code. For multi-user deployment add authenticated sessions, server-side roles, per-object checks, CSRF protections where relevant, and restrictive CORS. Localhost is not a substitute for access control on shared machines.

## 7. Evaluation and experimental method

1. Define a concrete decision/task and a deterministic baseline; build small manually verified fixtures before models.
2. Pre-register questions, primary metric, error categories and split rules; publish the intended benchmark protocol.
3. Freeze the held-out set; tune on dev only. Evaluate both overall and by relevant slice (language, document template, SKU demand pattern, source freshness, etc.).
4. Record raw counts, uncertainty intervals and failure cases. Bootstrap independent groups, not correlated rows. For time series use rolling origins and block-resampling when appropriate. Report denominator and whether results are conditional on answer coverage.
5. Compare paired predictions with the same corpus, context budget, allowed tools and generation settings; include seeds/repeats if output is stochastic. For RAG compare oracle evidence, no retrieval and distractors under controlled budgets. An LLM judge is supplementary; validate it against blind human labels and report disagreements.
6. Run smoke, unit, integration, end-to-end and negative security tests. Resource test on actual machine with warm/cold runs; report p50/p95 latency, peak RAM/VRAM, index size, tokens and throughput. CPU fallback and graceful degradation are release requirements.
7. Release scripts, benchmark manifests, environment and results with licenses and limitations. Never invent metrics or present synthetic success as real deployment impact.

Suggested quality gates: all critical safety/integrity tests pass; every exported result includes its input version; test run is reproducible; no access outside allowed scope; no private data in logs or public fixtures. Numerical performance targets in project plans are provisional goals, to be revised from validation data before test release.

## 8. Testing and release operations

Use pytest with fixture datasets that have known expected outputs. Keep CI fast and offline with fake model adapters; mark live local model tests separately. Add regression fixtures for every major bug. Use `ruff check .`, `pytest -q`, migration smoke test, dependency lock verification and frontend build in CI. Do not include private data, model binaries, database credentials or caches in Git. Scan for accidentally committed secrets and PII. Validate uploads by content, size, type, path, decoded complexity and archive limits; isolate parsers in a restricted worker for untrusted files. Keep OS and dependencies updated. Do not deserialize untrusted pickle/joblib models.

Deployment v1: native Ollama + local API + embedded DB + browser UI. Optional Docker Compose for DB, vector store and API, but keep Ollama native if GPU passthrough is difficult. Set resource limits, bind services to localhost, use named volumes and explicit health checks. Back up only required data and metadata; verify restoring a sample backup. Define deletion and retention: purge raw files and derivatives/index entries, keep minimal audit metadata where permitted. Disable remote telemetry or explicitly configure local-only tracing with redaction. Logs should have request ID, module, duration, status and sanitized errors; no full personal text by default.

## 9. Common development milestones

- Week zero: write requirements, data policy, hardware smoke tests, threat model and acceptance criteria. Create a small gold fixture.
- Milestone A: CLI vertical slice with real input -> deterministic output, tests and documentation.
- Milestone B: dataset pipeline and baseline metrics; versioned artifacts and reproducibility.
- Milestone C: project-specific ML/RAG/agent enhancement with bounded operations and evaluation.
- Milestone D: API, review UI, failure states, exports, deployment.
- Milestone E: frozen benchmark, ablation experiments, performance profiles, demo and release.

For each issue include a user story, inputs/outputs, implementation files, dependencies, acceptance tests, security checks, and a definition of done. Keep a Kanban backlog; implement one vertical slice before expanding features. Consider 4–10 hours a week estimates as a personal scheduling input, not a promise that the roadmap will fit your availability.

## 10. References for implementation

Official starting points: [Python](https://docs.python.org/3/), [uv](https://docs.astral.sh/uv/), [Ollama](https://docs.ollama.com/), [Qwen3 tags](https://ollama.com/library/qwen3), [FastAPI](https://fastapi.tiangolo.com/), [Pydantic](https://docs.pydantic.dev/), [SQLAlchemy](https://docs.sqlalchemy.org/), [Alembic](https://alembic.sqlalchemy.org/), [Qdrant](https://qdrant.tech/documentation/), [Sentence Transformers](https://sbert.net/), [LangGraph](https://docs.langchain.com/oss/python/langgraph/overview), [scikit-learn](https://scikit-learn.org/stable/), [DuckDB security](https://duckdb.org/docs/current/operations_manual/securing_duckdb/overview), [pytest](https://docs.pytest.org/), [Docker Compose](https://docs.docker.com/compose/), [React](https://react.dev/), [Streamlit](https://docs.streamlit.io/). Consult current documentation at implementation time; this pack deliberately avoids promising an untested dependency combination or latest release.
