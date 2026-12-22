# Security

OpsPilot 0.1 is a single-operator tool for a trusted machine. It is not hardened for shared or
internet-facing use.

## What it does

- **Read-only.** The tool list is fixed in code and reads a local database. There is no shell,
  arbitrary SQL, arbitrary URL or remediation tool. `ALLOW_MUTATING_TOOLS=true` stops startup.
- **Server-side scope.** Service, environment, run and time cutoff come from the server. The model
  picks a tool and a service from a list; anything else is rejected and recorded.
- **Untrusted text stays data.** Logs and runbooks are redacted, stripped of markup and quoted as
  evidence. The model's claims pass a deterministic check that never reads its prose.
- **Local by default.** The API binds to 127.0.0.1. Another address needs `API_TOKEN`.
  State-changing requests from a foreign browser origin are refused.
- **Prometheus.** `PROMETHEUS_URL` is operator configuration. URLs with credentials are refused,
  redirects are not followed, and only known metrics of catalogued services are requested.

## Known limits

- Redaction uses patterns and an attribute allowlist. It will miss secrets with unusual formats, and
  it keeps IP addresses. Sanitise real telemetry before ingesting it.
- One shared token, no user accounts or roles. Reviewer names are labels, not proof of identity.
- The database, checkpoints and backups are not encrypted. Use disk encryption.
- Prompt injection can still waste the model's budget or make its proposals useless. It cannot widen
  scope, and unsupported claims are dropped before a report is written.

## Reporting a problem

Open a private security advisory on the repository. Please do not include real telemetry.
