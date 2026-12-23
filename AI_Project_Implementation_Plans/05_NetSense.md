# NetSense — Intelligent ISP network monitoring and predictive analytics

**Full implementation plan | Time-series forecasting, anomaly detection, capacity planning and explainable AI**

Planning date: 22 December 2026. Proposed local-first software; CPU-only is sufficient. Read [shared engineering guide](00_Shared_Engineering_Guide.md). This extends your internet bandwidth forecasting preprint and ISP software experience into a practical, measurable decision-support product. It differs from OpsPilot: NetSense forecasts and monitors network link utilization over time; OpsPilot investigates application incidents across evidence sources. Share telemetry interfaces later, but build independently.

## 1. Product definition

A network operations engineer needs to know which links are becoming congested, whether utilization is unusual for time of day, and how soon demand may exceed safe capacity. NetSense ingests authorized telemetry, calculates reliable features, forecasts utilization with uncertainty, flags anomalies and generates evidence-based capacity recommendations. It distinguishes missing data, capacity change, congestion symptoms and unusual traffic; a statistical anomaly is not necessarily an outage or attack. It does not change router configuration, inspect packet payloads, scan networks, block traffic or automatically trigger costly capacity purchases.

Example: operator selects an edge link and 24-hour horizon. Dashboard displays historical utilization, forecast interval, sample completeness, threshold crossing risk, model baseline comparison and recent change events. A warning states that under current capacity and forecast assumptions the upper interval exceeds a configured operational limit in evening hours. Operator reviews underlying measurements and may plan capacity review. No claim that congestion has already occurred based only on forecast.

| Version | Scope |
|---|---|
| MVP | Synthetic 10 links, hourly/5-minute telemetry, seasonal baseline, rule alert, dashboard |
| V1 | Authorized Prometheus/SNMP export import, ML forecast, uncertainty, anomaly events, rolling evaluation |
| V2 | Hierarchical link/site aggregation, maintenance calendars, optional explainable LLM report and integration with OpsPilot |

## 2. System architecture and stack

```mermaid
flowchart TD
 S[Seeded simulation or authorized metrics export] --> I[Normalize counters and timestamps]
 I --> Q[Quality and completeness checks]
 Q --> T[Resampled Parquet time series]
 T --> F[Past-only features]
 F --> M[Seasonal baseline and ML forecast]
 F --> A[Residual and anomaly detector]
 M --> U[Calibrated intervals and capacity rules]
 A --> E[Alert grouping]
 U --> D[Dashboard and report]
 E --> D
 D --> H[Operator review]
```

| Component | Choice |
|---|---|
| Input | CSV/Parquet replay, authorized Prometheus range queries; optional approved SNMP exporter, no custom scanning |
| Storage | Parquet partitioned by date, DuckDB analytics, SQLite metadata |
| Data | Pandas or Polars, NumPy, PyArrow |
| Forecast | seasonal naive, statsmodels ETS/SARIMA, LightGBM or XGBoost CPU |
| Anomaly | robust seasonal residuals, Isolation Forest, configured SLO/threshold rules |
| Explainability | feature permutation / SHAP if justified; deterministic explanations |
| App | FastAPI, Streamlit/Plotly or React, pytest |
| Optional LLM | Ollama for sourced narrative only, disabled by default |

Install common base then `pip install numpy pandas pyarrow duckdb scikit-learn statsmodels lightgbm plotly`. If LightGBM installation is difficult use `HistGradientBoostingRegressor` first. No GPU required. Use 10–20 links and 90 days at 5-minute resolution (~0.5 million rows for 20 links); aggregate to 15-minute/hourly for initial experiments. Stream partitions, avoid full matrices of all features for massive networks. Limit model threads to available CPU and memory. Use native local stack, not full enterprise monitoring installation on a small laptop.

## 3. Data strategy and schemas

Primary data: seeded simulation with explicit underlying demand and capacity, normal usage and labelled events; authorized lab metrics or personal network measurements are the validation extension. Employer network telemetry is private; get written approval and aggregate/anonymize before any use. Never capture customer payloads, IP addresses, credentials or network topology beyond permission. Public reference: [CAIDA anonymized internet traces](https://www.caida.org/catalog/datasets/passive_dataset/) may require application/terms and are packet/flow observations, not a ready-labelled ISP link forecast dataset. Do not redistribute raw traces. Use only small authorized aggregates if obtained; do not make CAIDA a dependency for MVP. A synthetic benchmark demonstrates controlled behavior, not real ISP effectiveness.

| Table | Grain and columns |
|---|---|
| `links` | link_id, site_id, direction, display_name, timezone, owner, active interval |
| `capacity_history` | link_id, effective_from, effective_to, capacity_bps, source |
| `raw_samples` | link_id, event_time_utc, ingested_at, rx_bytes_counter, tx_bytes_counter, counter_width if known, rtt_ms, loss_pct, source, quality |
| `samples` | link_id, bin_start, observed_bps, capacity_bps, utilization, loss, latency, valid_count, missing_fraction, flags |
| `events` | event_id, link_id/group, event_type, onset/end, source, ground_truth_scope, severity, evidence |
| `forecast_runs` | origin, horizon, model version, data cutoff, input snapshot, metric |
| `predictions` | run_id, link_id, target_time, point_bps, lower_bps, upper_bps, threshold risk, status |
| `alerts` | link, onset, kind, evidence, severity, acknowledged_at, closed_at |

Keep receive/transmit directions separate unless definition explicitly combines them. Capacity is historical, not current applied retroactively. Store UTC; render Asia/Kathmandu for synthetic Nepal examples. Validate duplicates by `(source, link_id, event_time)`, reject impossible negatives and percentages outside ranges. Distinguish sample arrival timestamp from event time, and track late data. For counters compute `8*(current_bytes-previous_bytes)/elapsed_seconds`. If reset/wrap is ambiguous, mark interval invalid; do not assume negative rate zero. Use known counter width and device restart metadata only when safe. Prometheus `rate()` is an alternative when exporter semantics are reliable. Verify counter units and direction; no mixing bytes/s and bits/s. Actual rate utilization = observed bps / capacity_bps at event time; apparent >100% may be unit/capacity/data error; preserve and flag rather than blindly cap. Demand beyond capacity may be censored by throughput, so do not claim unmet demand from observed traffic alone.

### 3.1 Seeded simulator

Create `simulation/generate.py` with deterministic RNG and config: start time, link IDs/capacities, daily + weekly seasonality, link growth, correlated site-level variation, observation noise, calendar events and random missing intervals. Generate latent demand, observed throughput `min(demand, capacity)` for simulated links, latency/loss increasing with congestion according to an explicitly artificial function, counter bytes from rate integration. Record latent demand only in benchmark truth, not model features. Inject labelled event types: short traffic spike, sustained seasonal increase, gradual trend, partial telemetry loss, planned maintenance, capacity upgrade, sensor reset and unrelated metric noise. Use multiple seeds and time periods, include normal high-load periods and normal quiet weekends so models don't learn simplistic labels. Make event labels separate from observation files, include onset/end and cause. Generate repeated independent runs for testing; reserve seeds and event combinations for holdout. Explicitly state simulation assumptions and no claims of real-world failure distributions.

### 3.2 Ingestion and resampling

1. `ingest_csv` validates schema, units and timezones; stream chunked input, record file hash/row counts. Map approved sources through explicit source config.
2. For live import use a configured allowlisted endpoint and fixed metric identifiers, range limits and pagination; do not let LLM generate arbitrary network queries. Start replaying offline exports first. Query your own lab Prometheus via documented API; no traffic interception.
3. Calculate rates and quality flags before aggregating. Use time-weighted average rates if sample intervals unequal; for latency use mean or available quantile with defined meaning, don't average per-bin p95 as global p95. Set missing bins explicitly as NaN, preserve completeness. Do not interpolate long gaps or future information.
4. Partition cleaned Parquet by day/site; keep immutable snapshot and per-link quality summary. Dedup and incremental cursor; handle late arrivals through new snapshot version.
5. Create regular 15-minute or hourly timeline for forecast, with features that only use samples available at forecast origin. Do not include latent truth, future events or actual future utilization in model input.

## 4. Forecasting pipeline

Baseline 1 persistence; baseline 2 seasonal naive (same time yesterday/week); baseline 3 rolling seasonal median; baseline 4 ETS/SARIMA on a manageable subset. ML model: global LightGBM trained across links with lagged target, time features and static approved link features. Forecast throughput in bps or normalized utilization under known capacity. Keep horizon and forecast origin explicit. Start hourly, horizons 1, 6, 24 and 168 hours as separate tasks (long horizon needs sufficient history). For 15-minute data adapt lags and horizon. Use calendar hour/day-of-week encoded sine/cos, weekday indicator, known future holidays/maintenance only if available at origin, lag1/lag24/lag168, trailing mean/std/min/max (shift before rolling), recent missing fraction, capacity at origin and known planned capacity scenario. Fit categorical/normalization preprocessing only on training. New links cold-start via seasonal site baseline if enough comparable data; flag uncertainty.

```python
# One link, already regularized hourly and ordered by timestamp.
# Direct horizon-h target; features at t only use data observed <= t.
s = frame['observed_bps']
frame['lag_1'] = s.shift(1)
frame['lag_24'] = s.shift(24)
frame['lag_168'] = s.shift(168)
frame['mean_24'] = s.shift(1).rolling(24, min_periods=20).mean()
frame['target_h'] = s.shift(-h)
# Train only rows whose target timestamp is at/before the training cutoff.
```

Build per-link features using groupby; never let lag cross link boundaries. For each horizon train direct model or multi-output strategy; if recursive forecast used, explicitly simulate unavailable future lags instead of reading actuals. Model registry stores training time, training cutoff, feature names, hyperparameters, dataset hash and validation scores. Tune small grid (depth/leaf count, learning rate, estimators) on rolling dev windows. Seasonal baseline always available if model missing. Data split chronological, e.g. first 60% train, next 20% rolling dev/calibration, last 20% frozen rolling test; use origin cutoffs and ensure training labels end before origin. Optional leave-site-out test for generalization, not mixed with future-time evaluation.

### 4.1 Uncertainty and capacity scenarios

Train quantile regressors for 0.1/0.5/0.9 quantiles or calibrate residual quantiles on held-out rolling dev origins by horizon/link group. Enforce ordered bounds using documented method and validate coverage; do not silently label any interval "90%" unless chosen/calibrated accordingly. A central 80% interval nominally uses 10th/90th percentiles, not a failure probability. Report empirical coverage and width, including high-load slice and forecast horizon; if coverage poor, flag. For operational warnings use a configurable threshold (e.g. 80% of current planned capacity as a demo only), estimated expected number of intervals crossing and upper bound crossing. A forecast interval crossing is a risk signal, not certainty or calibrated probability unless separately validated. Allow hypothetical capacity scenario (+10%, +25%, operator-specified) on forecasted demand/throughput assumptions; avoid extrapolating latent demand from censored observations. Warn if model learned observed throughput cap. Output conservative planning note, not autonomous investment decision.

## 5. Anomaly detection and alerts

Separate `data_quality` events from `traffic_anomaly` and `capacity_risk`. Rule baseline: sustained high utilization for configured consecutive valid intervals, sustained loss/latency threshold, telemetry gap and counter reset. Robust seasonal residuals: compare current measurement against seasonal median or earlier model prediction made before observation; estimate median absolute deviation on healthy training residuals with floor for zero MAD. Isolation Forest on healthy train features (utilization, past-only lags, residual, loss, latency, rolling stats) with calibrated threshold from dev. Do not fit detector on test events or use future windows. Handle missing values via explicit flags and exclude invalid intervals from anomaly decisions. For each anomaly record contributing feature deviations and prior baseline; Isolation Forest score is not probability, SHAP/permutation explanations do not prove causality.

Alert policy: require persistence/hysteresis, merge adjacent same-link same-kind alerts, cool-down and acknowledge state. Group by known site/time only as correlation, not proof of shared fault. Avoid suppressing ongoing alerts merely due to user acknowledgement. Track onset, evidence sample IDs, observed metrics, threshold/config version, severity based on reviewed policy. Missingness should trigger monitoring-quality warning rather than low utilization alert. Optional LLM creates narrative from structured evidence IDs and exact values; deterministic report works when model unavailable. No automatic network remediation.

## 6. Application, API, security and testing

UI pages: Overview (link health, data freshness), Link detail (time series, forecast bands, observed/forecast cutoff, anomalies), Capacity planner (scenario inputs), Alerts (acknowledge/resolve/comment), Data imports and model evaluation. Chart actual and future series separately, show timezone, intervals and units; gaps visible. Provide link drilldown from site totals, distinguish sum throughput from weighted utilization. Export CSV forecasts and Markdown report with model/cutoff/assumptions. No raw IP/customer identifiers. API prefix `/api/v1`: POST `/imports`; GET `/links`; GET `/links/{id}/series?start=&end=&resolution=`; POST `/forecasts` (authorized link/horizon/as_of); GET `/forecasts/{id}`; GET `/alerts`; POST `/alerts/{id}/acknowledge`; POST `/scenarios`; GET `/evaluation/runs/{id}`. Validate time bounds and link access. Background single-worker jobs and snapshot consistency from shared guide. Repository modules `simulation/`, `ingestion/counters.py`, `features/`, `forecast/`, `anomalies/`, `capacity/`, `alerts/`. CLI `netsense simulate`, `import`, `train`, `backtest`, `detect`, `serve` to implement.

Use read-only collector credentials, no LLM network/command tools, no employer endpoints in repo, allowlisted sources, redacted logs, per-link access. Protect telemetry exports and enforce retention. Tests: known byte delta and rate, counter reset, missing bins, timezone and capacity upgrade boundary, no cross-link lag, training target cutoff, empty WAPE denominator, naive forecast known result, interval ordering, high-normal evening not falsely marked in fixture, alert merge/hysteresis, duplicate import, missing source and model fallback, denied link, stale snapshot. Integration: simulate 30 days -> import -> train -> replay next week -> alert/forecast UI -> export.

## 7. Evaluation and research plan

Forecast metrics MAE (bps), RMSE, WAPE = sum absolute error / sum absolute actual (undefined if denominator zero), sMAPE with documented zero convention, interval empirical coverage and width, capacity-threshold event precision/recall and warning lead time. Report per-link, horizon, congestion vs normal and aggregate weighted/unweighted. Compare persistence, seasonal naive, ETS and ML on identical rolling origins. Anomaly point F1 plus event-level precision/recall with preregistered overlap matching, false alarms/link/day and detection delay; avoid generous point-adjusted F1 inflating results. Distinguish injected event truth from human labelled real telemetry. Evaluate calibration on actual traffic only if authorized. Ablations: lags vs calendar vs capacity features, missingness handling, residual-only vs Isolation Forest, uncertainty vs point-only policy. Use block/group bootstrap over independent time windows/link groups with dependence noted. CPU runtime, peak RAM, training and prediction throughput. Set target improvement over seasonal baseline on dev, not fabricated performance; critical data-quality and security tests all pass. Research title: *Uncertainty-Aware Network Demand Forecasting and Explainable Anomaly Detection for Resource-Constrained ISPs*. Novelty needs literature comparison and realistic data.

## 8. Seven-week development sequence

| Week | Tasks | Deliverable/gate |
|---|---|---|
| 1 | Schemas, seeded simulator, quality rules | Counter fixture and event manifest |
| 2 | Replay import, rate calculation, resampling, dashboard prototype | Reconciled data/coverage report |
| 3 | Seasonal baselines, rolling evaluation and lag features | Leakage tests and baseline table |
| 4 | LightGBM/ETS, intervals, model registry | Dev horizon/coverage comparison |
| 5 | Residual and ML anomaly detection, alert state machine, capacity scenario | Event-level tests and false alarms report |
| 6 | API, UI, exports, optional approved collector | End-to-end replay demo, read-only policy |
| 7 | Frozen test, ablations, resource profile and documentation | Reproducible release and honest limitations |

Demo with explicit simulated data: healthy evening peak, injected congestion, missing telemetry, capacity upgrade, compare 24-hour predictions, inspect threshold warning and evidence, acknowledge alert, export report. Deliver simulator config, data card, trained model metadata, benchmark scripts, tests, visualization and README. References: [Prometheus querying API](https://prometheus.io/docs/prometheus/latest/querying/api/), [CAIDA data](https://www.caida.org/catalog/datasets/passive_dataset/), [statsmodels](https://www.statsmodels.org/), [LightGBM](https://lightgbm.readthedocs.io/), [scikit-learn IsolationForest](https://scikit-learn.org/stable/modules/generated/sklearn.ensemble.IsolationForest.html). Verify licenses and authorized telemetry access before implementation. Code is illustrative; results and hardware fit not yet tested.
