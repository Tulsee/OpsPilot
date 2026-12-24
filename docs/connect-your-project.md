# Connect your own project

This guide connects a Node.js (Express, NestJS, Next.js) or FastAPI project to OpsPilot. OpsPilot then watches it, opens
an incident when it returns errors or becomes slow, and writes a report about the likely cause.

```
your services  --/metrics-->  Prometheus  -->  OpsPilot  -->  dashboard on http://127.0.0.1:8000
```

[Prometheus](https://prometheus.io) is a free program that collects measurements every 15 seconds. OpsPilot only reads
from it. It cannot change your project.

**Is this what you need?** OpsPilot is a single-user tool for one machine and sends no email or chat messages. It suits
development, demos, learning and staging. For a production system that must wake someone up, use an alerting product
such as Grafana or Sentry, and OpsPilot beside it if you like. See [what to expect](#what-to-expect).

Contents: [1. Before you start](#1-before-you-start) · [2A. Node.js](#2a-nodejs) · [2B. FastAPI](#2b-fastapi) ·
[3. Describe your project](#3-describe-your-project) · [4. Start Prometheus](#4-start-prometheus) ·
[5. Start OpsPilot](#5-start-opspilot) · [6. Test it](#6-test-it) · [Problems](#problems)

## 1. Before you start

- OpsPilot is installed as in the [quick start](../README.md#quick-start).
- Docker Desktop is running (for Prometheus).
- Your service does not use port 8000, which OpsPilot uses. To move OpsPilot instead, set `APP_PORT`.

The files used below are in [`examples/connect`](../examples/connect).

## 2A. Node.js

There are two ways. Use the first unless you have a reason not to.

| | Automatic | By hand |
|---|---|---|
| Changes to your code | None | One middleware, plus a wrapper around each query and call you want measured |
| Requests, response times, status codes | All | All |
| Database queries | All (PostgreSQL, MongoDB, MySQL) | Only those you wrap, any database |
| Calls to other services | All | Only those you wrap |
| Packages to install | 10 | 1 |

### Automatic (recommended)

**1. Install.** In your project, as one line:

```
npm install prom-client@15 @opentelemetry/api@1.9.1 @opentelemetry/sdk-trace-node@2.12.2 @opentelemetry/instrumentation@0.223.3 @opentelemetry/instrumentation-http@0.223.3 @opentelemetry/instrumentation-undici@0.33.0 @opentelemetry/instrumentation-express@0.71.1 @opentelemetry/instrumentation-pg@0.76.0 @opentelemetry/instrumentation-mongodb@0.76.0 @opentelemetry/instrumentation-mysql2@0.69.0
```

Keep these exact versions. In December 2026 the newest ones do not fit together, and the installation fails.

**2. Copy** [`opspilot-auto.cjs`](../examples/connect/node/opspilot-auto.cjs) next to your `package.json`.

**3. Load it at start.** Only the start command in `package.json` changes:

| Project | Start command |
|---|---|
| Express, JavaScript, also with `"type": "module"` | `node --require ./opspilot-auto.cjs server.js` |
| NestJS or compiled TypeScript | `node --require ./opspilot-auto.cjs dist/main.js` |
| Next.js, after `next build` | `node --require ./opspilot-auto.cjs node_modules/next/dist/bin/next start` |

With nodemon, PM2 or another tool, set `NODE_OPTIONS` to `--require ./opspilot-auto.cjs` in its environment instead.
A `require` line inside your code is not enough when the project uses `import`, because imports run first.

**4. Check** http://localhost:9464/metrics after opening a few pages.

What it measures without further work:

| What | Details |
|---|---|
| Every incoming request | Express 4 and 5, NestJS on Express, Next.js: with route pattern, status and time. Other frameworks: without the pattern |
| Every database query | `pg` 8, `mongodb` driver 3.3 to 7 and Mongoose on top of it, `mysql2`. Also through TypeORM, and other libraries that use these drivers. Background jobs are included |
| Waiting for a free database connection | `pg` only |
| Every outgoing HTTP call | `fetch`, axios and everything else built on Node's `http` |

It does not see: Redis, SQLite, SQL Server, Prisma versions that bring their own database engine, gRPC, message queues, and
Mongoose before 5.7. Use the wrappers below for what matters to you.

| Setting (environment variable) | Meaning |
|---|---|
| `METRICS_PORT` | Port of the metrics page, 9464 by default. Give each service on the same machine its own |
| `METRICS_HOST` | 127.0.0.1 by default, so the page is not public. Set `0.0.0.0` if Prometheus runs on another machine, on Linux in Docker, or if your service runs in a container |
| `METRICS_TOKEN` | Optional password for the page, also needed in `prometheus.yml` |

**Cost:** in a small test it added 0.3 to 0.5 ms to a request and about 110 MB of memory. If a package is missing or the port is taken,
it prints a warning and your application runs on without metrics.

**Do not combine it** with other OpenTelemetry setups in the same process, for example Sentry 8 or later. This was not tested,
and one of the two may stop working. Use the way by hand there.

### By hand

```
npm install prom-client
```

Copy [`opspilot-metrics.cjs`](../examples/connect/node/opspilot-metrics.cjs) next to your `package.json`, for TypeScript also
[`opspilot-metrics.d.cts`](../examples/connect/node/opspilot-metrics.d.cts). Do not load both files.

**Express.** Register it before every other middleware and route. With `import` only the first line differs:
`import { metrics } from "./opspilot-metrics.cjs";`

```js
const { metrics } = require("./opspilot-metrics.cjs");

const app = express();
app.use(metrics);            // first
```

If your entry file is in `src/`, use `"../opspilot-metrics.cjs"`. After a build to `dist/` that path still fits,
because `dist/` is also one level below `package.json`.

**NestJS** on Express, in `src/main.ts`:

```ts
import { metrics } from "../opspilot-metrics.cjs";

const app = await NestFactory.create(AppModule);
app.use(metrics);            // before app.listen
```

The page is `/metrics` on the port of your service, so change the port in `prometheus.yml` (step 3).
It is as public as your service, see [below](#check-the-metrics).

**Database queries.** Wrap the call that waits for the database. It returns what your query returns and passes errors on:

```js
const { timeQuery } = require("./opspilot-metrics.cjs");

const user  = await timeQuery(() => User.findById(id));                              // Mongoose
const rows  = await timeQuery(() => pool.query("SELECT * FROM orders WHERE id = $1", [id])); // pg
const order = await timeQuery(() => prisma.order.findUnique({ where: { id } }));     // Prisma
const item  = await timeQuery(() => this.items.findOneBy({ id }));                   // TypeORM
```

Start with the queries on your busiest endpoints. You do not need all of them.

**Calls to other services.**

```js
const { callDependency } = require("./opspilot-metrics.cjs");

const response = await callDependency("pricing", () => fetch(`${PRICING_URL}/prices/${id}`));
const result   = await callDependency("payments", () => axios.post(url, body));
```

The name is a fixed word you choose. Never put an ID or URL in it. Status 5xx and no answer count as errors, 4xx does
not.

### Several processes

One metrics address must stand for one process. With PM2 in cluster mode or Node's `cluster`, only one worker gets the port,
or the numbers jump between workers. Run one process, or give each its own `METRICS_PORT` and its own service id
(`api-1`, `api-2`).

## 2B. FastAPI

```
pip install prometheus-client
```

Copy [`opspilot_metrics.py`](../examples/connect/python/opspilot_metrics.py) next to your `main.py`. If that folder is a
package (you start it with `uvicorn app.main:app`), import it as `from app.opspilot_metrics import add_metrics`.

```python
from fastapi import FastAPI
from opspilot_metrics import add_metrics

app = FastAPI()
add_metrics(app)
# ... your routes
```

Call `add_metrics` after your other `app.add_middleware(...)` lines: the last one added is the outermost and sees
everything. Call it before you create a MongoDB client.

That one line measures:

| What | Details |
|---|---|
| Every incoming request | Route pattern, status and time. Unhandled exceptions count as 500 |
| Database queries | SQLAlchemy (also async, and SQLModel on top of it) and PyMongo |
| Outgoing calls | `httpx` and `requests` |

For other libraries, such as plain `psycopg` or `asyncpg`, wrap the call. This also works around `await`:

```python
from opspilot_metrics import call_dependency, time_query

with time_query():
    row = await connection.fetchrow(query, order_id)

with call_dependency("pricing") as call:
    response = await my_client.get(url)
    call.status = response.status_code
```

Run one worker. With `uvicorn --workers 4` each worker counts separately, with the problem described under
[several processes](#several-processes). Start it on a free port: `uvicorn main:app --port 8001`.

## Check the metrics

Open a few pages of your service, then its metrics page: http://localhost:9464/metrics (Node.js, automatic) or `/metrics` on
the port of the service (by hand, FastAPI). You should see lines like this, with route patterns and not real IDs:

```
http_requests_total{route="/orders/:id",status="200"} 2
```

**On a public server** a page on the port of the service shows your routes and traffic to anyone. Block `/metrics` in your reverse proxy, or set
the environment variable `METRICS_TOKEN` for your service and the same value in `prometheus.yml` (step 3).

## 3. Describe your project

In the OpsPilot folder, copy the example settings. Folders named `configs-*` are ignored by git.

```powershell
Copy-Item -Recurse examples\connect\configs configs-myapp      # PowerShell
```

```bash
cp -r examples/connect/configs configs-myapp                   # macOS, Linux
```

| File | Change |
|---|---|
| `prometheus.yml` | The port of each service, and its name in `labels: {service: ...}` |
| `services.yaml` | One entry per service, with the same names |
| `detection.yaml` | Optional: when to alert |
| `evidence_policy.yaml` | Optional: which causes may be reported |
| `agent.yaml`, `retrieval.yaml` | Leave as they are |

The example describes two services: `api` (Node.js, metrics on port 9464), which calls `pricing` (FastAPI, port 8001). For a single
service, delete `pricing` in **both** files and set `dependencies: []`.

**`services.yaml`:** names use lower case letters, digits, `-` and `_`. `dependencies` lists the services that this one
calls. In `expected_metrics` keep only what the service really exports:

| Metric | Node.js automatic | By hand, FastAPI |
|---|---|---|
| `http_requests_total`, `http_request_duration_seconds` | Keep | Keep |
| `db_query_duration_seconds` | Keep | Keep if queries are measured |
| `db_pool_wait_seconds` | Keep | Remove |
| `dependency_request_duration_seconds` | Keep if the service calls others | Keep if calls are measured |

**`detection.yaml`:** an alert fires when a limit under `rules` is passed for two minutes in a row:

| Signal | Default limit (`absolute`) |
|---|---|
| `high_error_rate` | More than 5% of requests end in 5xx |
| `high_latency` | The slowest 5% of requests take more than 500 ms |
| `dependency_errors`, `dependency_slow` | The same, for calls to other services |
| `pool_wait_high` | The slowest 5% of waits for a database connection take more than 200 ms |

There is no separate alert for slow queries. They count as a cause once requests become slow.

Minutes with fewer than `min_requests: 20` requests are not judged. If your service is always slower than 500 ms, raise
`absolute`, otherwise it will alert all the time. After changing a file, restart OpsPilot.

## 4. Start Prometheus

Run this once in the OpsPilot folder:

```powershell
docker run -d --name myapp-prometheus -p 127.0.0.1:9090:9090 --add-host host.docker.internal:host-gateway -v "${PWD}/configs-myapp/prometheus.yml:/etc/prometheus/prometheus.yml:ro" prom/prometheus:v3.5.0
```

Open http://127.0.0.1:9090/targets. Every service must be **UP** before you continue.

Later: `docker stop myapp-prometheus`, `docker start myapp-prometheus`, and `docker restart myapp-prometheus` after
changing `prometheus.yml`.

If your services run in Docker Compose, add Prometheus to the same network and use the Compose service name in
`targets`, for example `api:9464`, in place of `host.docker.internal:9464`. Set `METRICS_HOST=0.0.0.0` for the Node.js service.

## 5. Start OpsPilot

Use a separate database, so that the demo incidents and yours do not mix:

```powershell
# PowerShell
$env:CONFIG_DIR = "./configs-myapp"
$env:PROMETHEUS_URL = "http://127.0.0.1:9090"
$env:DATABASE_URL = "sqlite:///./var/myapp.db"
$env:CHECKPOINT_DB = "./var/myapp-checkpoints.db"
$env:INDEX_DIR = "./var/myapp-index"
uv run opspilot serve
```

```bash
# macOS, Linux
CONFIG_DIR=./configs-myapp PROMETHEUS_URL=http://127.0.0.1:9090 DATABASE_URL=sqlite:///./var/myapp.db \
CHECKPOINT_DB=./var/myapp-checkpoints.db INDEX_DIR=./var/myapp-index uv run opspilot serve
```

The `$env:` lines last until you close the window. To keep them, put the same names in a file called `.env` (without
`$env:` and quotes). The demo then uses your settings too.

Open http://127.0.0.1:8000. After about two minutes your services appear with their numbers.

## 6. Test it

Do this on a development copy, not in production.

1. Add a route that fails on purpose.

   ```js
   app.get("/break-me", (req, res) => res.status(500).json({ error: "test" }));   // Express
   ```

   ```python
   @app.get("/break-me")                                                          # FastAPI
   def break_me():
       raise RuntimeError("test")
   ```

2. Send normal traffic for at least five minutes, so that OpsPilot knows what is usual, then the failing route for three.
   Change the port and the normal path to yours. Save as `traffic.mjs` and run `node traffic.mjs`:

   ```js
   const base = "http://localhost:3001";
   const start = Date.now();
   while (Date.now() - start < 8 * 60_000) {
     const path = Date.now() - start < 5 * 60_000 ? "/" : "/break-me";
     await fetch(base + path).then((r) => r.text()).catch(() => {});
     await new Promise((done) => setTimeout(done, 1000));
   }
   ```

3. Two to three minutes after the errors start, an incident appears under **Incidents**. Open it and choose
   **Investigate**. The `playbook` method needs no AI model and takes a few seconds. `agentic` needs Ollama and takes a
   minute or so.
4. Remove the route.

## What to expect

The files in this guide were tested on Windows with small test services, a real Prometheus 3.5.0 and light traffic. After
about five normal minutes the faults were switched on:

| Measured with | Fault | Reported by the `playbook` method |
|---|---|---|
| Automatic file, Express and PostgreSQL | Queries take 0.9 seconds | Slow queries (*supported*) |
| Automatic file, Express and PostgreSQL | Eight queries at once share one connection | Connection pool full, and slow queries (both *supported*) |
| Automatic file, Express | An outside service answers 503 | Calls to another service fail (*supported*) |
| By hand, Express calling FastAPI | The FastAPI service fails | One incident for both: calls to another service fail (*supported*), and the other service returns errors (*plausible*) |
| By hand, NestJS | A simulated query becomes slow | Slow queries (*supported*) |
| By hand, Next.js | None | No incident |

The automatic file was also checked with NestJS 12, Next.js 16, Express 4, ES modules, MongoDB (Mongoose 5 and 9), MySQL (on
MariaDB) and TypeORM, and on Node.js 20, 22 and 26. It has not run in a large project or under heavy load.

These were simple, strong faults in small programs. Real problems are less clear.

- **Errors, slowness and missing measurements** are what it detects. Wrong results with status 200, crashes of
  background jobs and browser errors are invisible to it.
- **It names a service, its failing and slow endpoints, and a kind of cause, not a line of code.** The endpoints are on the
  incident page and cover at most the last hour of the incident. "Slow" uses the `high_latency` limit in `detection.yaml`. Live mode reads measurements only, not logs or traces.
  A cause seen in one signal alone is reported as *plausible* with the verdict *insufficient evidence*. Measured queries and
  calls give it the second signal it needs.
- **It shows that requests fail, not the error text.** Keep your logs or an error tracker for messages and stack traces.
- **Only listed causes can be reported.** They are in `evidence_policy.yaml`, and you can add your own.
- **The limits are guesses.** They were not tuned on your system. Expect to adjust them in the first days.
- **The bundled runbooks belong to the demo lab.** To use your own, create a folder with documents in the format of
  [`knowledge/`](../knowledge), set `KNOWLEDGE_DIR` to it and run `uv run opspilot index-knowledge` with the same settings.
- An incident that is still open at midnight UTC starts again in the next day's run.

More: [operations](operations.md), [limitations](limitations.md), [data dictionary](data_dictionary.md).

## Problems

| Symptom | Fix |
|---|---|
| Target is DOWN, "connection refused" | The service is not running, or the port in `prometheus.yml` is wrong |
| Target is DOWN on Linux only | Containers cannot reach 127.0.0.1 there. Set `METRICS_HOST=0.0.0.0` (or let the service listen on it) behind a firewall |
| "[opspilot] metrics are off" | A package is missing. Repeat the install command |
| "[opspilot] no metrics page on port ..." | Another service uses the port. Set another `METRICS_PORT`, also in `prometheus.yml` |
| Only `unmatched` routes, or no queries (Node.js, automatic) | The file was loaded too late. Use `--require` in the start command, not a line in the code |
| Target is DOWN, "401" | `METRICS_TOKEN` and `credentials` in `prometheus.yml` differ |
| Target is DOWN, "404" | By hand: `metrics` is registered after a catch-all route. Move it to the top |
| Target is UP, but OpsPilot shows no data | The `service` label and the id in `services.yaml` differ, or `PROMETHEUS_URL` is not set in this window |
| OpsPilot stops with "unknown dependencies" | `dependencies` names a service that is not in `services.yaml` |
| OpsPilot stops with "unknown metrics" | `expected_metrics` holds a name that is not in the [data dictionary](data_dictionary.md#metrics) |
| "Telemetry missing" incidents | The service or Prometheus stopped, or your computer slept |
| No incident despite errors | Fewer than 20 requests per minute, less than two full minutes, or the errors are 4xx |
| Query or dependency numbers stay at 0 (Node.js, by hand) | Two copies of `opspilot-metrics.cjs` are loaded, each with its own counters. Keep one |
| Port 9090 is taken | Use `-p 127.0.0.1:9095:9090` and `PROMETHEUS_URL=http://127.0.0.1:9095` |
