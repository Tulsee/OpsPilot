# OpsPilot

Local-first incident investigation with evidence you can open. OpsPilot reads telemetry, detects an incident,
runs a fixed set of read-only checks and drafts a report. Every claim links to a stored observation, and a person
approves or rejects the draft.

![Investigation report with ranked causes and linked evidence](docs/images/investigation.png)

Watch the [92-second demo](docs/demo.mp4) (captions, no sound, synthetic data).

## Problem and users

An on-call engineer with several services must find out what failed, where it started and what is still unknown,
often across separate metric, log and trace tools. OpsPilot collects that in one place, on one machine, without
sending telemetry to a cloud service. It suits students, small teams and anyone studying how far small local
models can be trusted with this task.

## What it does and does not do

- Detects errors, latency, pool waits and missing telemetry, and groups related alerts into one incident.
- Queries metrics, logs, traces, changes and runbooks through ten read-only tools.
- Uses a small local model for proposals, or a fixed playbook without any model.
- Checks each proposed cause against written evidence rules. When the evidence is thin, it says so.
- **Does not** change any system, prove causation, or recognise causes outside its list.

All included incidents are synthetic. See [limitations](docs/limitations.md) before trusting a result.

## Architecture

Recorded runs or Prometheus → validation and redaction → SQLite → detection → incident → investigation
(collect, retrieve, plan, run tools, propose, verify, draft) → human review. One process holds the API, worker and
dashboard. Details and diagram: [docs/architecture.md](docs/architecture.md).

## Prerequisites

- Python 3.12, [uv](https://docs.astral.sh/uv/), Node.js 22 or newer (to build the dashboard)
- 8 GB RAM without a model, 16 GB with the default model
- Optional: [Ollama](https://ollama.com) with `ollama pull qwen3.5:0.8b`
- Optional: Docker, for a Qdrant server or Prometheus

Developed on Windows 11. The Python tests and dashboard build are also set up for Linux in CI.

## Quick start

```
uv sync --locked --extra dense
cd frontend && npm ci && npm run build && cd ..
uv run opspilot demo
uv run opspilot serve
```

Open http://127.0.0.1:8000, or http://127.0.0.1:8000/docs to try the API. The first run downloads a 90 MB embedding model. Without `--extra dense` search is
lexical only and no download happens. `uv run opspilot doctor` shows what is missing.

## Reproduce a lab incident

`demo` records two synthetic incidents: waiting for pool connections (S03) and slow queries with the storage
signals hidden (S10). Others: `uv run opspilot demo --scenario S01 --seed 3`. The [lab guide](lab/README.md)
lists all eleven scenarios and the live services.

For live metrics from Prometheus, see [operations](docs/operations.md#live-metrics).

## Use it with your own project

[Connect your own project](docs/connect-your-project.md) explains the setup for Node.js (Express, NestJS, Next.js) and
FastAPI. One file measures all requests, database queries and outgoing calls without changes to your code.

## Investigate and review

In the dashboard open an incident and choose **Investigate**. From a terminal:

```
uv run opspilot investigate --incident-id <id> --mode playbook    # or agentic
```

An example of the output: [docs/example-report.md](docs/example-report.md). Reports stay drafts until someone
reviews them in the dashboard.

## Evaluation

Measured on 44 held-out synthetic runs. Method, tables and caveats:
[docs/evaluation.md](docs/evaluation.md).

| Method | Correct first cause | False confident claims | Seconds (median) |
|---|---|---|---|
| Fixed playbook, no model | 28/28 | 0/12 | 0.3 |
| Small model alone, adaptive tools | 4/28 | 12/12 | 35 |
| Full system (model plus evidence gate) | 28/28 | 0/12 | 35 |

**The default 0.8B model added no accuracy over the playbook in this benchmark.** The evidence gate made its output safe
to show. In a small follow-up on development runs, a 4B model named causes far better but still claimed one in every
healthy or undecidable run unless the gate was on. The perfect scores come from a small synthetic lab whose faults and rules were written together, so do not
expect them elsewhere. The rule detector found 40 of 40 faults without a false alert.

## Resource usage

4 cores, 16.9 GB RAM, CPU only, model qwen3.5:0.8b. Server start 3.91 s, idle 333 MB.

| Investigation | Seconds | App peak MB | Ollama peak MB |
|---|---|---|---|
| playbook, cold | 4.6 | 621 | 55 |
| playbook, warm | 0.9 | 636 | 55 |
| agentic, cold model | 53 | 641 | 1452 |
| agentic, warm model | 35 | 641 | 1452 |

Each case was measured once in the running application. While the model worked, the overview API answered in 27 ms
(median). Ingestion stored about 19,800 records per second.

## Data and licensing

The code is under the [MIT licence](LICENSE). Runbooks, services and telemetry are invented for this project.
Benchmark recordings are generated from seeds, not committed; a small healthy sample is in `data/samples`.
Loghub samples and model weights have their own terms and are not included.

## Security and privacy

The application listens on 127.0.0.1 and has no tool that changes anything. Redaction is partial: sanitise real
telemetry first. See [SECURITY.md](SECURITY.md).

## Development

```
uv run pytest -n 3 -m "not llm and not live and not benchmark"
uv run ruff check . && uv run mypy
cd frontend && npm test
```

Shortcuts are in the [Makefile](Makefile). More documentation:
[operations](docs/operations.md), [data dictionary](docs/data_dictionary.md), [model card](docs/model_card.md),
[evaluation](docs/evaluation.md), [paper draft](docs/paper/manuscript.md), [design decisions](docs/adr/), [demo script](docs/demo-script.md).

## Roadmap and contributions

Open work: a reviewed study with engineers, incidents written by someone else, a larger model on suitable hardware,
live logs and traces. See [CONTRIBUTING.md](CONTRIBUTING.md) and the [changelog](CHANGELOG.md).
