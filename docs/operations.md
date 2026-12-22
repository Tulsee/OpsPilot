# Operations

Run commands from the repository root. `uv run opspilot doctor` checks storage, index and model.

## Start and stop

`uv run opspilot serve` starts the API, one worker and the dashboard at http://127.0.0.1:8000.
Stop it with Ctrl+C. A running investigation continues from its last checkpoint after a restart.

| URL | Shows |
|---|---|
| `/health/live` | The process answers |
| `/health/ready` | Database, index, model and metric source. A missing model or source is `degraded`, not down |
| `/metrics` | Prometheus metrics of OpsPilot itself, without incident IDs |

## Settings

Copy `.env.example` to `.env`. Most used: `OLLAMA_MODEL`, `LLM_ENABLED`, `DATABASE_URL`, `DATA_ROOT`,
`PROMETHEUS_URL`, `CONFIG_DIR`, `TELEMETRY_RETENTION_DAYS`. Invalid values stop startup.

## Live metrics

1. Start the lab: `uv run python -m lab.runner serve`.
2. Start Prometheus with `configs/prometheus.local.yaml` (native) or
   `docker compose --profile observability up -d`. If port 9090 or 6333 is taken, set `PROMETHEUS_PORT` or `QDRANT_PORT`.
3. Set `PROMETHEUS_URL=http://127.0.0.1:9090` and start OpsPilot.

The monitor polls every 15 seconds and uses one run per UTC day, `live-<environment>-<date>`. It scores
a window 15 seconds after it closes. If Prometheus is unreachable, detection waits and the dashboard
shows the source as degraded. After an outage of up to an hour the gap is filled from Prometheus.
Live runs contain metrics only, so log and trace evidence is missing and some causes can only be
reported as insufficient evidence. An incident still open at midnight UTC starts again in the new run.

## Correcting incidents

On the incident page you can merge a duplicate, move selected alerts to a new incident, and record a cause that you
confirmed outside OpsPilot. Merged incidents stay readable. None of this changes an existing report.

## Postmortems

After approving a report, choose **Write a postmortem** on the investigation page. Edit the suggested text, remove
anything private and publish it. It is stored under `DATA_ROOT/postmortems`, indexed with the runbooks and offered to
later investigations as guidance, never as evidence. Approval alone publishes nothing. Backups include these files.

## Knowledge base

Edit files under `knowledge/`, then run `uv run opspilot index-knowledge`. The new version replaces
the old one only after both indexes validate. Only approved documents valid at the incident's cutoff
are retrieved. To withdraw a document, set `valid_until` and rebuild.

## Backup, restore, retention, deletion

```
uv run opspilot backup --out var/backups
uv run opspilot restore --backup var/backups/<folder> --target var/restored   # must be empty
uv run opspilot retention                      # expires raw telemetry older than the limit
uv run opspilot delete-run --run-id <id> --confirm <id>   # telemetry, reports and checkpoints
```

Backups use SQLite's backup API, so they are safe while the server runs. The vector index is not
included; rebuild it. Retention keeps the evidence snapshots that reports cite. Deleting a run does
not remove it from older backups.

## When something is wrong

| Symptom | Check |
|---|---|
| Reports say "deterministic fallback" | `ollama list`, `OLLAMA_MODEL`, `LLM_TIMEOUT_SECONDS`. The reason is in the report |
| Investigations take minutes | Expected on a CPU. Use the playbook mode or a smaller model |
| Queue is full (429) | Wait or cancel; one investigation runs at a time |
| "Storage low" error | Free disk space, run retention |
| No runbooks in reports | `uv run opspilot index-knowledge` |
| `sentence-transformers` missing | `uv sync --locked --extra dense`; without it search is lexical only |
