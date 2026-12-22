# Model card

OpsPilot trains no language model. It uses these components.

| Component | Default | Role | Runs on |
|---|---|---|---|
| Language model | `qwen3.5:0.8b` through Ollama | Chooses follow-up queries, proposes causes | CPU |
| Embeddings | `sentence-transformers/all-MiniLM-L6-v2` | Runbook search | CPU |
| Isolation Forest | scikit-learn, 100 trees | Offline comparison only | CPU |
| Log templates | Drain3 | Groups log messages | CPU |

## Language model

- **Input:** the incident scope, compact measured facts with IDs, short runbook excerpts and the list of
  known causes. Raw logs, settings and secrets are not included.
- **Output:** JSON that must match a schema. Services, causes and tools come from closed lists. One repair
  attempt follows invalid output, then the fixed playbook takes over.
- **Settings:** temperature 0, 4,096 context tokens, at most five calls per investigation.
- **It does not decide.** Reported verdicts, numbers and next checks come from code, not from model text.
- **Observed weakness:** it tends to repeat the order of the candidate list and to attach citations that
  do not support the cause. See [evaluation.md](evaluation.md).
- **Why this size:** it fits beside other programs on a 16 GB laptop. `qwen3.5:4b` gave clearly better raw answers in the
  [model comparison](evaluation.md#choice-of-local-model), but it needed up to 6.7 GB and about three times as long. An
  earlier attempt had to be stopped when free memory fell below 400 MB. With more free memory it is the better choice:
  set `OLLAMA_MODEL=qwen3.5:4b` and `LLM_TIMEOUT_SECONDS=240`.

The model weights have their own licence. Check it before redistribution or commercial use.

## Isolation Forest

Fitted on healthy training sessions, threshold set on healthy development sessions, seed 42. It is loaded
only if its checksum and feature version match. It does not raise alerts in the running system.

## Out of scope

Automatic remediation, decisions about people, security attribution, and any system whose causes are not in
the policy.
