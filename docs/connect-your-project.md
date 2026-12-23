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

### Install

In your Node.js project:

```
npm install prom-client
```

Copy [`opspilot-metrics.cjs`](../examples/connect/node/opspilot-metrics.cjs) next to your `package.json`. For TypeScript
also copy [`opspilot-metrics.d.cts`](../examples/connect/node/opspilot-metrics.d.cts).

The file gives you three functions:

| Function | Use |
|---|---|
| `metrics` | Middleware. Answers `GET /metrics` and measures every other request |
| `timeQuery(fn)` | Measures one database query |
| `callDependency(name, fn)` | Measures one call to another service |

`metrics` alone is enough to detect errors and slowness. The other two let OpsPilot say **why**.

### Express

Register it before every other middleware and route:

```js
const express = require("express");
const { metrics } = require("./opspilot-metrics.cjs");

const app = express();
app.use(metrics);            // first
app.use(express.json());
// ... your routes
app.listen(3001);
```

With `"type": "module"` or TypeScript, only the import differs:

```js
import { metrics } from "./opspilot-metrics.cjs";
```

If your entry file is in `src/`, use `"../opspilot-metrics.cjs"`. After a build to `dist/` that path still fits,
because `dist/` is also one level below `package.json`.

### NestJS

In `src/main.ts`:

```ts
import { NestFactory } from "@nestjs/core";
import { metrics } from "../opspilot-metrics.cjs";
import { AppModule } from "./app.module";

async function bootstrap() {
  const app = await NestFactory.create(AppModule);
  app.use(metrics);          // before app.listen
  await app.listen(3001);
}
void bootstrap();
```

`/metrics` stays at the root even with `setGlobalPrefix("api")`. This is for the default Express platform, not for
`@nestjs/platform-fastify`. If your build puts the entry file at `dist/src/main.js`, use `require` with a path that fits,
or copy the file into `dist/`.

### Next.js

Next.js has no place that sees every request with its final status, so start it with a small custom server.
Create `server.js` next to `package.json` (name it `server.cjs` if your project has `"type": "module"`):

```js
const http = require("node:http");
const next = require("next");
const { metrics } = require("./opspilot-metrics.cjs");

const app = next({ dev: process.env.NODE_ENV !== "production" });
const handle = app.getRequestHandler();
app.prepare().then(() => {
  http.createServer((req, res) => metrics(req, res, () => handle(req, res))).listen(process.env.PORT ?? 3000);
});
```

Run `next build`, then `node server.js` with `NODE_ENV=production`. Two limits:

- It does not work on Vercel or other serverless hosts, where no process keeps running.
- All routes are counted together as `unmatched`. Requests for scripts and images count too, which hides slow pages a
  little. If your API is a separate Express or NestJS service, measuring that one is more useful.

### Database queries

Wrap the call that waits for the database. It returns what your query returns and passes errors on:

```js
const { timeQuery } = require("./opspilot-metrics.cjs");

const user  = await timeQuery(() => User.findById(id));                              // Mongoose
const rows  = await timeQuery(() => pool.query("SELECT * FROM orders WHERE id = $1", [id])); // pg
const order = await timeQuery(() => prisma.order.findUnique({ where: { id } }));     // Prisma
const item  = await timeQuery(() => this.items.findOneBy({ id }));                   // TypeORM
```

Start with the queries on your busiest endpoints. You do not need all of them.

### Calls to other services

```js
const { callDependency } = require("./opspilot-metrics.cjs");

const response = await callDependency("pricing", () => fetch(`${PRICING_URL}/prices/${id}`));
const result   = await callDependency("payments", () => axios.post(url, body));
```

The name is a fixed word you choose. Never put an ID or URL in it. Status 5xx and no answer count as errors, 4xx does
not.

### Several processes

One `/metrics` address must stand for one process. With PM2 in cluster mode or Node's `cluster`, each request to
`/metrics` reaches a random worker and the numbers jump. Run one process, or give each its own port and its own
service id (`api-1`, `api-2`).

## 2B. FastAPI

```
pip install prometheus-client
```

Copy [`opspilot_metrics.py`](../examples/connect/python/opspilot_metrics.py) next to your `main.py`. If that folder is a
package (you start it with `uvicorn app.main:app`), import it as `from app.opspilot_metrics import ...`.

```python
from fastapi import FastAPI
from opspilot_metrics import add_metrics

app = FastAPI()
add_metrics(app)
# ... your routes
```

Call `add_metrics` after your other `app.add_middleware(...)` lines: the last one added is the outermost and sees
everything.

Queries and calls to other services use `with`, which also works around `await`:

```python
from opspilot_metrics import call_dependency, time_query

@app.get("/orders/{order_id}")
async def order(order_id: int):
    with time_query():
        row = await db.fetch_one(query, {"id": order_id})
    with call_dependency("pricing") as call:
        response = await client.get(f"{PRICING_URL}/prices/{order_id}")
        call.status = response.status_code
    return {**row, **response.json()}
```

Run one worker. With `uvicorn --workers 4` each worker counts separately, with the problem described under
[several processes](#several-processes). Start it on a free port: `uvicorn main:app --port 8001`.

## Check the metrics

Open a few pages of your service, then look at its `/metrics`, for example http://localhost:3001/metrics. You should see
lines like this, with route patterns and not real IDs:

```
http_requests_total{route="/orders/:id",status="200"} 2
```

**On a public server** this page shows your routes and traffic to anyone. Block `/metrics` in your reverse proxy, or set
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

The example describes two services: `api` (Node.js, port 3001), which calls `pricing` (FastAPI, port 8001). For a single
service, delete `pricing` in **both** files and set `dependencies: []`.

**`services.yaml`:** names use lower case letters, digits, `-` and `_`. `dependencies` lists the services that this one
calls. In `expected_metrics` keep only what the service really exports:

| Metric | Keep it if you use |
|---|---|
| `http_requests_total`, `http_request_duration_seconds` | `metrics` / `add_metrics` (always) |
| `db_query_duration_seconds` | `timeQuery` / `time_query` |
| `dependency_request_duration_seconds` | `callDependency` / `call_dependency` |

**`detection.yaml`:** an alert fires when a limit under `rules` is passed for two minutes in a row:

| Signal | Default limit (`absolute`) |
|---|---|
| `high_error_rate` | More than 5% of requests end in 5xx |
| `high_latency` | The slowest 5% of requests take more than 500 ms |
| `dependency_errors`, `dependency_slow` | The same, for calls to other services |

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
`targets`, for example `api:3001`, in place of `host.docker.internal:3001`.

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

The files in this guide were tested once, on Windows, with four small test services (Express 5, NestJS 12, Next.js 16
and FastAPI), a real Prometheus 3.5.0 and light traffic. After about five normal minutes two faults were switched on:

| Fault | Reported by the `playbook` method |
|---|---|
| `pricing` (FastAPI) fails, and `api` (Express) calls it | One incident for both. `api`: calls to another service fail (*supported*). `pricing`: the service itself returns errors (*plausible*) |
| Queries in the NestJS service become slow | Slow queries (*supported*) |
| Next.js service, no fault | No incident |

These were simple, strong faults in small programs. Real problems are less clear.

- **Errors, slowness and missing measurements** are what it detects. Wrong results with status 200, crashes of
  background jobs and browser errors are invisible to it.
- **It names a service and a kind of cause, not a line of code.** Live mode reads measurements only, not logs or traces.
  A cause seen in one signal alone is reported as *plausible* with the verdict *insufficient evidence*. Using
  `timeQuery` and `callDependency` gives it the second signal it needs.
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
| Target is DOWN on Linux only | The service listens on 127.0.0.1, which containers cannot reach there. Listen on `0.0.0.0` behind a firewall |
| Target is DOWN, "401" | `METRICS_TOKEN` and `credentials` in `prometheus.yml` differ |
| Target is DOWN, "404" | `metrics` is registered after a catch-all route. Move it to the top |
| Target is UP, but OpsPilot shows no data | The `service` label and the id in `services.yaml` differ, or `PROMETHEUS_URL` is not set in this window |
| OpsPilot stops with "unknown dependencies" | `dependencies` names a service that is not in `services.yaml` |
| OpsPilot stops with "unknown metrics" | `expected_metrics` holds a name that is not in the [data dictionary](data_dictionary.md#metrics) |
| "Telemetry missing" incidents | The service or Prometheus stopped, or your computer slept |
| No incident despite errors | Fewer than 20 requests per minute, less than two full minutes, or the errors are 4xx |
| Query or dependency numbers stay at 0 (Node.js) | Two copies of `opspilot-metrics.cjs` are loaded, each with its own counters. Keep one |
| Port 9090 is taken | Use `-p 127.0.0.1:9095:9090` and `PROMETHEUS_URL=http://127.0.0.1:9095` |
