# Data dictionary

All times are UTC. Sources use ISO 8601 with an offset; storage uses integer microseconds.
Unknown fields are rejected. A bad record is counted and quarantined by reason; the rest of the
file is still imported.

## Run manifest (`data/manifests/<run_id>.json`)

`schema_version` (1.0), `run_id` (opaque), `environment`, `source_kind`, `timezone` (UTC) and `files`,
each with `kind` (logs, metrics, spans, changes), a path inside `data/raw/<run_id>/` and its SHA-256.
A changed file is refused. A manifest never holds the scenario or the cause.

## Fields shared by every record

| Field | Meaning |
|---|---|
| `run_id`, `environment`, `service` | Scope. The service must exist in the catalog |
| `observed_at` | When OpsPilot could first know the record. Cutoffs apply to this field |
| `event_time` | When it happened |
| `source_kind` | For example `synthetic_lab`, `live_prometheus`, `synthetic_isp` |

## Metrics

Counters and histogram buckets stay cumulative, as Prometheus exports them. Resets are handled when
rates are calculated. `sample_id` removes duplicates.

| Metric | Kind | Unit |
|---|---|---|
| `http_requests_total` | counter | requests |
| `http_request_duration_seconds` | histogram | seconds |
| `dependency_requests_total` | counter | requests |
| `dependency_request_duration_seconds` | histogram | seconds |
| `db_pool_wait_seconds`, `db_query_duration_seconds` | histogram, simulated in the lab | seconds |
| `queue_delay_seconds` | histogram | seconds |
| `process_resident_memory_bytes` | gauge | bytes |
| `process_cpu_seconds_total` | counter | seconds |
| `link_utilization_ratio`, `link_packet_loss_ratio` | gauge | ratio, 0 to 1 |
| `link_latency_ms` | gauge | milliseconds |

Labels are limited to: `route`, `status`, `duration_ms`, `dependency`, `method`, `simulated`, `link`,
`interface`.

## Logs, spans, changes

- **Log:** `event_id`, `severity`, `message` (redacted), optional event code, `trace_id`, allowed attributes.
- **Span:** `trace_id`, `span_id`, `parent_span_id`, `operation`, `start_time`, `end_time`, `status`.
- **Change:** `change_id`, `event_time`, `version`, `summary`.

## Feature windows

One row per service and closed 60-second window: request count and rate, error rate, latency p50 and
p95, dependency error rate and latency, pool wait, query time, queue delay, error log count, share of
unknown log templates, time since the last change, coverage and freshness. A missing value stays
missing; it is never stored as zero.

## Investigation records

| Table | Content |
|---|---|
| `alerts`, `incidents`, `incident_events` | Findings, groups and their versioned lifecycle |
| `investigations`, `jobs`, `investigation_events` | Frozen scope, queue state, progress |
| `tool_calls`, `evidence` | Every request with its status, and immutable observations with IDs |
| `reports`, `reviews`, `audit_events` | Structured drafts, decisions, who did what |

## Ground truth (`data/truth/<run_id>.json`)

Read only by `evaluation/`: scenario, causes, fault start and end, accepted dispositions, whether the
injection was verified, and the split.
