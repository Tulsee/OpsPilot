# Data

Everything here is synthetic. It is produced by the bounded lab in `lab/`; no customer,
employer or production telemetry is used.

| Path | Content | In git |
|---|---|---|
| `raw/<run>/` | logs, spans, changes (JSONL) and metrics (Parquet) | no |
| `truth/<run>.json` | ground truth, read by the evaluator only | no |
| `manifests/<run>.json` | SHA-256 manifest the runtime verifies before ingestion | no |
| `manifests/split.json` | frozen session-level train/dev/test split | copy in `evaluation/results/split.json` |
| `samples/` | small committed demo sessions | yes |

Regenerate the benchmark dataset (deterministic for a given code version):

    uv run python -m evaluation.splits

Sessions come from a virtual-time simulator that shares its latency and fault model with the live
HTTP lab. "Pool wait" and "query" are simulated delays, not measurements of a real database.
Sessions whose fault injection could not be verified are excluded before splitting.
