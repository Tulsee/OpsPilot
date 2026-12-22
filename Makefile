# Thin shortcuts. On Windows without make, run the commands directly (see README).
.PHONY: setup infra migrate seed lab run demo test evaluate stop
setup:      ## install locked dependencies, build the dashboard
	uv sync --locked --extra dense
	cd frontend && npm ci && npm run build
infra:      ## optional Qdrant server
	docker compose up -d
migrate:
	uv run opspilot migrate
seed:       ## import the committed healthy sample and index the approved documents
	uv run opspilot migrate
	uv run opspilot index-knowledge
	DATA_ROOT=data/samples uv run opspilot ingest --manifest data/samples/manifests/run-d0ed2c6401.json
lab:        ## live monitored services with finite traffic
	uv run python -m lab.runner serve
run:
	uv run opspilot serve
demo:       ## bounded scenario: ingest, detect, investigate
	uv run opspilot demo
test:       ## offline tests, no model needed
	uv run pytest -n 3 -m "not llm and not live and not benchmark"
evaluate:   ## smoke benchmark on development runs; needs generated data and Ollama
	uv run opspilot evaluate --split dev --limit 3
stop:       ## stop optional containers, keep their data
	docker compose --profile observability stop
