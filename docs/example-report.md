# INC-0001: gateway: elevated error rate

**Report status:** approved. **Environment:** local-demo. **Affected services:** gateway, orders.

Interval 2026-12-05T10:16:00Z to 2026-12-05T10:21:15Z (UTC). Evidence cutoff 2026-12-05T10:21:15Z. Reference window 2026-12-05T10:10:45Z to 2026-12-05T10:15:45Z.

No system changes were executed. This report is decision support for an engineer.

## Disposition

**supported_hypothesis**: Supported hypothesis, not independently confirmed causation.

## Impact

- orders http_p95_latency rose from 134 ms to 2822 ms, 510 samples `E03`
- orders http_error_rate rose from 0.0% to 24.7%, 510 samples `E04`
- orders http_request_rate was 1.7 rps \(reference 1.58 rps\), 510 samples `E05`

## Data quality

- orders metric coverage 95%, stopped streams: none `E02`

## Timeline

- 2026-12-05T10:16:00Z gateway: dependency_errors began `E01`
- 2026-12-05T10:16:00Z gateway: dependency_slow began `E01`
- 2026-12-05T10:16:00Z gateway: high_error_rate began `E01`
- 2026-12-05T10:16:00Z gateway: high_latency began `E01`
- 2026-12-05T10:16:00Z orders: high_error_rate began `E01`
- 2026-12-05T10:16:00Z orders: high_latency began `E01`
- 2026-12-05T10:16:00Z orders: pool_wait_high began `E01`
- 2026-12-05T10:18:12.575284Z slowest sampled trace through orders: 2091.4 ms `E12`

## Hypotheses

### 1. db_pool_contention in orders

Requests wait a long time to acquire a storage connection. Verdict: **supported**, evidence strength: strong, proposed by: playbook.

orders http_p95_latency rose from 134 ms to 2822 ms \[E03\]; orders db_pool_wait_p95 rose from 14.23 ms to 1952 ms \[E06\]; orders logs: POOL_WAIT_TIMEOUT x125 \(reference x0\); DEPENDENCY_ERROR x1 \(reference x0\) \[E11\]; 5 slowest traces for orders: largest growth in db.pool.wait \[E12\].

- Supporting: `E03` `E06` `E11` `E12`
- Contradicting: none
- Guidance: `D01` `D02`

Alternatives not excluded: none.

## Missing observations

- None recorded.

## Next checks

- Review read-only pool usage, configured size and peak concurrent requests.
- Compare statement duration with pool acquisition wait over the same interval.

## Evidence

- `E01` (ok) alerts: gateway dependency_errors, gateway dependency_slow, gateway high_error_rate, gateway high_latency, orders high_error_rate, orders high_latency
- `E02` (ok) orders metric coverage 95%, stopped streams: none
- `E03` (ok) orders http_p95_latency rose from 134 ms to 2822 ms
- `E04` (ok) orders http_error_rate rose from 0.0% to 24.7%
- `E05` (ok) orders http_request_rate was 1.7 rps \(reference 1.58 rps\)
- `E06` (ok) orders db_pool_wait_p95 rose from 14.23 ms to 1952 ms
- `E07` (ok) orders db_query_p95 was 30.75 ms \(reference 33.99 ms\)
- `E08` (ok) orders queue_delay_p95 was 6.55 ms \(reference 5.61 ms\)
- `E09` (ok) orders dependency_p95_latency was 96.44 ms \(reference 96.37 ms\)
- `E10` (ok) orders dependency_error_rate was 0.3% \(reference 0.0%\)
- `E11` (ok) orders logs: POOL_WAIT_TIMEOUT x125 \(reference x0\); DEPENDENCY_ERROR x1 \(reference x0\)
- `D01` (ok) Storage connection-pool wait, revision 3, section Symptoms
- `D02` (ok) Slow storage statements, revision 2, section Symptoms
- `D03` (ok) Request latency triage, revision 2, section Symptoms
- `D04` (ok) Storage connection-pool wait, revision 3, section Next diagnostic checks
- `E12` (ok) 5 slowest traces for orders: largest growth in db.pool.wait
- `E13` (ok) changes to orders: none recorded
- `E14` (ok) payments http_p95_latency was 95.05 ms \(reference 95.18 ms\)
- `E15` (ok) payments http_error_rate was 0.3% \(reference 0.0%\)
- `E16` (ok) payments http_request_rate was 1.28 rps \(reference 1.58 rps\)
- `E17` (ok) payments logs: AUTHORIZATION_UNAVAILABLE x1 \(reference x0\)

## Limitations and warnings

- A supported hypothesis is not independently confirmed causation.
- Metrics that move together may share a cause that was not observed.
- Telemetry comes from a synthetic laboratory; storage stages are simulated.

## Run details

- investigation_id: inv-7d977f8c6582
- mode: playbook
- index_version: idx-539e702f133c76dc
- topology_version: 1
- policy_version: 1
- created: 2026-12-22T17:06:29.341706Z
- agent_config: 1
- hypotheses_from: playbook
- tool_calls: 9
- model_calls: 0
- compute_ms: 276

## Review

- 2026-12-22T17:06:38.873642Z local-engineer: **approve** 
