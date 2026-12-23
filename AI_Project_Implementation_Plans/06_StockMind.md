# StockMind — Retail inventory intelligence and replenishment optimization

**Full implementation plan | Demand forecasting, statistical uncertainty, optimization and decision support**

Planning date: 22 December 2026. Proposed local CPU application. Follow [shared engineering guide](00_Shared_Engineering_Guide.md). Matches ERP/e-commerce experience and classical ML skills. Focus on a measurable business decision: what to order, in what quantity, for which SKU and store, under service and budget constraints. Avoid adding an LLM where numerical optimization is better.

## 1. Product and business process

A retail manager imports daily sales, inventory snapshots, purchase orders, supplier lead times and costs. StockMind validates data, forecasts future demand, estimates stockout exposure, computes replenishment candidates, solves constrained order recommendations, and displays expected cost/service trade-offs with explanations. Manager reviews, adjusts and approves a proposal exported to CSV. The app does not place orders or transfer money. It cannot infer true demand from censored sales without stockout information. Mark unavailable inputs and refuse optimization when costs/capacity are missing rather than inventing them.

| Release | Scope |
|---|---|
| MVP | One store, 50 SKUs, synthetic stock and lead-time data, seasonal naive forecast, reorder-point policy, report |
| V1 | 100–500 SKU-store series, LightGBM/ETS/intermittent demand, forecast intervals, replay inventory simulation, constrained optimizer, approval UI |
| V2 | Perishable items, supplier schedules, promotions, hierarchical forecasts, uncertain lead times, multi-store transfers as proposals |

Use case: SKU-A on hand 25 units, on-order 10, backorders 0, lead-time demand forecast 50 and chosen safety stock 10. Inventory position 35, reorder point 60. Proposed reorder depends on target stock, case pack, lead time and budget; a stock deficit of 25 does not necessarily equal order quantity. The UI shows calculations, assumptions, dates and uncertainty, not a black-box "buy more" message.

## 2. Architecture and stack

```mermaid
flowchart TD
 A[Sales inventory and purchase orders] --> V[Validation and snapshot]
 V --> S[Daily SKU-store demand series]
 S --> F[Forecast baseline and ML]
 F --> U[Demand and lead-time uncertainty]
 V --> P[Inventory position and constraints]
 U --> R[Replenishment policy]
 P --> R
 R --> O[Budget supplier and pack optimizer]
 O --> M[Replay simulator and cost comparison]
 M --> H[Manager approval and export]
```

Python, Pandas/Polars, DuckDB/Parquet, SQLite, scikit-learn, statsmodels, LightGBM CPU, OR-Tools CP-SAT or SciPy MILP, FastAPI, Streamlit/Plotly, pytest. Install common packages plus `pip install pandas numpy pyarrow duckdb scikit-learn statsmodels lightgbm ortools plotly`. Pin versions after smoke test; optimization uses integer pack quantities and integer minor currency costs. No GPU or vector DB needed. Optional local LLM can summarize approved structured reports only. Target 16 GB RAM, 500 series × 365–730 days; start 50 SKUs and avoid expensive per-series grid searches. Limit solver time, threads and memory; return best feasible solution/status, not falsely "optimal" after timeout.

## 3. Data acquisition and model

Sources: [UCI Online Retail II](https://archive.ics.uci.edu/dataset/502/online+retail+ii) provides real historical sales transactions with price, quantity and cancellation indicators, not supplier lead times, on-hand stock, unconstrained demand, holding or stockout costs. Use sales for demand proxy after documented cleaning; do not claim real stockout or savings performance. [M5 competition data](https://github.com/Mcompetitions/M5-methods) includes daily sales, calendar and price information; review competition terms and select 1 store / 50–200 items to fit local RAM. It also does not provide all inventory constraints. Build a separate reproducible synthetic inventory environment with complete demand and cost truth. Authorized real store CSV can be added later with consent and anonymized IDs.

| Entity | Grain and important fields |
|---|---|
| `products` | SKU, category, unit, case_pack, min_order, shelf_life_days (optional), active |
| `stores` | store_id, timezone, storage limits |
| `sales_daily` | date, store, SKU, observed_units, returns, price_minor, currency, stockout_flag, source |
| `inventory_snapshot` | as_of, store, SKU, on_hand_sellable, reserved/backorders, source |
| `purchase_orders` | PO, SKU/store/supplier, ordered_at, ordered_qty, received_qty, ETA, status, cancellation |
| `supplier_terms` | supplier/SKU, lead_time_distribution/nominal days, case pack/MOQ, order schedule, unit cost, valid_from |
| `constraints` | budget_minor, capacity units/volume, service targets, ordering calendar, currency |
| `forecast` | origin, SKU/store, target_date, point, lower, upper, model/data version |
| `proposal_lines` | proposal_id, SKU, quantity, expected arrival, cost, policy/solver status, reasons |

Use integer units for discrete products and explicitly separate returns from demand. Preserve raw lines and source keys; avoid deduping legitimate repeated invoice lines solely by matching fields. Validate nonnegative on-hand, ordered/received consistency, pack >0, currency and as-of times, unknown costs. Define whether reserves or backorders are subtracted once; no double counting. Distinguish store/day with known zero sales from absent file and closed store. Price and promotion known at origin can be future features, actual unknown future prices cannot. Record freshness of on-hand/PO data and fail on stale snapshots beyond configured limit. Cancellations, returns and invalid price lines quarantined or handled by reviewed source-specific rule. Use one currency per scenario. UCI price is GBP; synthetic scenario NPR if desired, no mixing.

### 3.1 Synthetic demand and stock simulator dataset

Implement `simulation/generator.py`: 50–200 SKU-store series with different demand types (regular, weekly seasonal, intermittent, trend, promotional bursts), nonnegative stochastic demand (Poisson or negative binomial plus zero-inflation for intermittent), correlated category effects and seasonal known calendar. Assign lead time sampled from explicit distribution, case packs, MOQ, supplier and capacity, unit costs, holding and lost-sale penalty with synthetic units. Create hidden daily latent demand and observable sales `min(available, demand)` under lost-sales policy, stock ledger, actual receipts and order history. Optional backorder policy as separate experiment. Separate simulation truth from model-visible data; never train on hidden unmet demand unless deliberately comparing oracle. Seed multiple independent environments and reserve holdout scenarios. Test ledger mass balance daily. Synthetic assumptions explicitly labelled; do not claim validated economics from simulation alone.

## 4. Data preparation and forecasting

Build complete daily timeline for active SKU/store; distinguish known zero, missing, censored. Use pre-demand availability if supplied and flag lost-sales days. For no inventory data use observed sales proxy and report censoring limitation. For synthetic tests compare forecasting observed sales versus oracle demand (oracle not available in deployed model). Consider training on in-stock days, masked/censored-aware modeling or scenario sensitivity, not blind interpolation of stockouts. ABC segmentation by historical revenue/volume (known at cutoff) and XYZ by variability/intermittency; thresholds configurable, use for evaluation and policy prioritization, not immutable labels. Cold-start SKU use category median/analogue if approved, flag low evidence.

Baselines: last value, moving average, seasonal naive day-of-week, Croston/SBA/TSB-style intermittent demand baseline (implement and unit-test method or verified library). Compare ETS for regular series and global LightGBM across SKU-store with lagged demand proxy, day/week/month, promo known at origin, price known at origin, category, historical stockout/missing flags. Forecast 7, 14, 28 days or supplier lead time + review period. Fit train only, direct horizon or recursive strategy with no future observed lags. Evaluate rolling origins, hold out time blocks and optionally new SKUs. Avoid random row split. Example feature function:

```python
# after sorting and creating a regular daily panel per SKU/store
keys = ['store_id', 'sku']
g = panel.groupby(keys, sort=False)['observed_units']
panel['lag7'] = g.shift(7)
panel['mean28'] = g.transform(lambda s: s.shift(1).rolling(28, min_periods=14).mean())
panel['target7'] = g.shift(-7)
# Train rows only when target date is inside the training interval.
```

Train small hyperparameter grid on rolling dev data, nonnegative forecasts, preserve zero-demand series, model registry with feature/cutoff/hash. Use quantile regression or empirical residual bootstrap to create demand scenarios, calibrate intervals on dev; simulate cumulative lead-time demand using coherent sampled paths (not just sum daily upper quantiles). Preserve demand correlation across days and uncertainty in supplier lead times where data supports it. Report coverage and width at relevant horizons and slices. New products and long lead times may have sparse history; abstain from confident recommendation, permit manual assumption visibly.

## 5. Replenishment policy and optimization

### 5.1 Deterministic policy baseline

Define inventory position `IP = on_hand_sellable + confirmed_on_order - backorders_or_committed_not_already_excluded`. Exclude cancelled/unconfirmed orders; account for scheduled arrival if using time-phased projection. Periodic review every R days, lead time L days. Base-stock target S = chosen quantile of cumulative demand across L+R days under calibrated scenarios. Reorder candidate `max(0, S-IP)` rounded up to case pack, considering MOQ and storage/budget. Continuous review variant reorder point = mean lead-time demand + safety stock, trigger IP <= point. Safety stock can be empirical `q_tau(D_L)-mean(D_L)`, floor zero where policy requires; normal approximation only if assumptions are plausible. Cycle service probability differs from fill rate (units fulfilled/units demanded), so measure both in simulation. Target service levels (e.g. 95%) are configurable goals, not guaranteed. Track on-order arrival dates; simple IP alone may conceal stockout before next receipt. Display projected daily stock balance and lead time risk.

### 5.2 Optimization with OR-Tools

Model one review run as a bounded allocation problem, not full stochastic multi-period optimization in MVP. For SKU i, decision `x_i` integer case packs, `q_i=pack_i*x_i`. Candidate upper bound determined by allowed capacity, demand and max order; optional binary `y_i` for MOQ/fixed ordering cost. Budget `sum(unit_cost_minor_i*q_i + fixed_cost_i*y_i) <= budget`. Capacity `sum(volume_i*q_i) <= available_storage_volume` under documented simplification; supplier MOQ/order schedule and per-SKU max. Use conservative stock-at-arrival projection. Minimize weighted expected shortages and holding cost (scenario-based) plus ordering cost; choose units carefully and keep all CP-SAT objective coefficients integers. For a simple linear baseline define shortage relative to target and excess with slack variables. Do not combine scores with arbitrary monetary interpretation; if penalty is preference weight, label it. Example skeleton:

```python
from ortools.sat.python import cp_model
m = cp_model.CpModel()
# items validated with integer costs, case packs, targets and bounds.
x = {i.sku: m.NewIntVar(0, i.max_packs, f'p_{i.sku}') for i in items}
short, excess = {}, {}
for i in items:
    q = i.pack * x[i.sku]
    short[i.sku] = m.NewIntVar(0, i.shortfall_bound, f's_{i.sku}')
    excess[i.sku] = m.NewIntVar(0, i.excess_bound, f'e_{i.sku}')
    m.Add(short[i.sku] >= i.target - i.inventory_position - q)
    m.Add(excess[i.sku] >= i.inventory_position + q - i.target)
    # add MOQ/fixed costs, timing and capacity constraints before use
m.Add(sum(i.cost_minor*i.pack*x[i.sku] for i in items) <= budget_minor)
m.Minimize(sum(i.shortage_weight*short[i.sku] + i.holding_weight*excess[i.sku] for i in items))
solver = cp_model.CpSolver()
solver.parameters.max_time_in_seconds = 10
solver.parameters.num_search_workers = 2
status = solver.Solve(m)
# Only read solution values for FEASIBLE or OPTIMAL; verify all constraints independently.
```

This is a deliberately simplified one-review proxy objective; full service/cost estimates come from simulation. Validate variable bounds, scale integers to avoid overflow, handle infeasible/no-solution statuses, return feasible candidate or safe zero-order/manual review only when policy allows, never label infeasible plan approved. Compare greedy priority allocation and independent order-up-to policy. Explain each item using target, IP, pack, constraints, marginal shortage reduction and binding budget; do not claim unique causal importance from solver alone. Freeze proposal data/version; revalidate stock/PO freshness, cost and approval hash before export. Human can edit and revalidate constraints; no external purchase.

## 6. Inventory backtest and business evaluation

Implement discrete-day simulator with explicit event ordering: receive scheduled POs -> observe start inventory -> realize demand -> serve available units -> record lost sales/backorders -> charge costs -> at configured review time make decision using data available then -> create future receipts. Preserve order lag, no same-day lookahead unless ordering assumption explicitly allows. Use common random demand and lead-time paths across policies (pre-generated independent of policy decisions as much as feasible); document seed coupling. No negative inventory unless separate backorder ledger. Test conservation `ending=starting+receipts-sales+accepted_returns-adjustments`. Simulate lead-time variability, promotion, seasonality, supplier delays, budget stress, slow movers and demand shocks. Compare current baseline (fixed reorder point), seasonal naive+order-up-to, ML forecast+policy, optimized allocation and oracle only as upper reference. Same costs, initial stock and scenario horizon, warm-up excluded; no future-demand leakage. Include uncertainty/cost sensitivity rather than one optimistic scenario.

Forecast metrics MAE, WAPE with zero denominator handling, bias, quantile pinball loss, empirical interval coverage. Business metrics fill rate, cycle service level, stockout days, lost units, avg inventory, inventory turnover (defined for cost), holding/ordering/lost-sale simulated costs, constraint violation count and solver time/gap. Report by SKU demand class/category and scenario. Cost reduction = (baseline minus method)/baseline only for nonzero baseline and identical scenario; explicitly synthetic. Bootstrap scenario or SKU-store groups; report uncertainty and trade-off frontier. Research question: do forecast uncertainty and constrained allocation improve simulated service/cost under censored sales and uncertain lead times? Candidate title *Uncertainty-Aware Demand Forecasting and Constrained Replenishment for Small Retailers*. Validate related work and real-world limitations.

## 7. App, API, security and release

Pages: Import & quality, SKU overview, Forecast detail (observed vs forecast, censored days), Replenishment workbench (inventory position and reasons), Budget/scenario simulator, Approval history, Model evaluation. Show currency, cutoff, stock freshness, case pack, lead time, confidence/interval, expected arrival, solver status. Export versioned proposal CSV only after reviewer action; show manual adjustments and reason. No automatic ordering. DB tables for source versions, feature/model runs, forecasts, inventory policies, proposals/lines, simulations, reviews and audit. API `/api/v1`: POST `/imports`; GET `/products`; GET `/products/{sku}/forecast`; POST `/forecast-runs`; POST `/proposals` with snapshot and policy; GET `/proposals/{id}`; POST `/proposals/{id}/revisions`; POST `/proposals/{id}/approve`; GET `/proposals/{id}/export`; POST `/simulations`; GET `/simulations/{id}`. Use background jobs, versioned state and idempotency. Repository `ingestion/`, `forecast/`, `inventory/policy.py`, `optimization/solver.py`, `simulation/`, `evaluation/`, `review/`. CLI targets `stockmind seed`, `import`, `train`, `forecast`, `propose`, `backtest`, `serve`.

Security: no customer-level data necessary, aggregate transaction files, restrict uploads and supplier cost access, local-only logs, sanitized exports. Tests: zero sales vs missing, return/cancellation, mixed currency rejection, negative stock error, order arrival timing, partial receipts, no double-count reservations, case pack/MOQ, budget/capacity infeasible, solver timeout, stale approval, duplicate export, no target leakage, intermittent naive forecast, simulator ledger conservation, all-zero WAPE, no future promo leakage. Integration: seed -> import -> backtest -> forecast -> proposal -> edit -> approve -> export. All hard constraint tests pass; numerical accuracy target set after dev baseline, no guaranteed savings.

## 8. Seven-week implementation roadmap

| Week | Build | Acceptance |
|---|---|---|
| 1 | Synthetic SKU demand/ledger, schemas and 5-SKU hand fixture | Conservation, deterministic seed |
| 2 | Retail import, daily panel, data quality, baseline dashboard | Correct censoring/missing flags |
| 3 | Forecast baselines, LightGBM, rolling dev | Leakage-free comparison |
| 4 | Uncertainty scenarios, IP, reorder policies | Hand-computed reorder tests |
| 5 | OR-Tools allocation and simulator | Feasible solution independently verified, baseline cost/service report |
| 6 | API, review UI, approval/export | End-to-end workflow, no real orders |
| 7 | Frozen test, sensitivity, performance, docs and demo | Reproducible release and measured limitations |

Deliver synthetic generator and cost assumptions, dataset card, model registry, solver config/status, simulation predictions, evaluation script, README and video. Demo regular/intermittent SKUs, stockout warning, budget-limited proposal, impossible constraint, reviewer adjustment, and policy comparison. References: [UCI Retail II](https://archive.ics.uci.edu/dataset/502/online+retail+ii), [M5 methods/data](https://github.com/Mcompetitions/M5-methods), [OR-Tools CP-SAT](https://developers.google.com/optimization/cp/cp_solver), [LightGBM](https://lightgbm.readthedocs.io/), [statsmodels](https://www.statsmodels.org/). Data availability, real cost conventions, model performance and exact solver settings remain untested; code is illustrative.
