# Contributing

Thank you for looking. Small, tested changes are the easiest to accept.

1. Open an issue first if the change alters behaviour, storage or the evidence policy.
2. Write a failing test, then the change.
3. Run the checks from the [README](README.md#development). CI runs them on Linux.
4. Describe what you measured, including what did not work.

## Rules that protect the project

- **Tools stay read-only.** No tool may change a monitored system, run shell commands or take free SQL.
- **Every claim needs a stored observation.** Do not let model text become evidence.
- **Nothing after the cutoff** may reach an investigation.
- **The test split is closed.** Never tune prompts, thresholds or rules on it. A new variant that was inspired by
  test results is exploratory and needs new held-out runs.
- **No private data.** Only synthetic or clearly licensed telemetry. Never commit credentials.
- The application must never read `lab/scenarios` or `data/truth`.

## Changing data formats

A new database field needs an Alembic migration. A new API field needs `frontend/openapi.json` and the generated types
rebuilt (`uv run python scripts/export_openapi.py`, then `npm run types` in `frontend`).

Report security problems as described in [SECURITY.md](SECURITY.md), not in a public issue.
