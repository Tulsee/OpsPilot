# Evaluation

All tables: [evaluation/results/tables.md](../evaluation/results/tables.md), generated from the raw files next to it.
The dashboard's Evaluation page shows the same numbers.

## Main findings

1. **The small model did not improve diagnosis here.** The full system and the fixed playbook without a model
   both named the right first cause in 28 of 28 held-out single-cause runs. The playbook took about 0.3 seconds,
   the full system about 35.
2. **The evidence gate does the work.** The same model without the gate was right in 4 of 28 runs. It also claimed a
   cause in all 12 runs that were healthy or could not be decided. With the gate it claimed none.
3. **The model rarely backs up its claims.** Nearly every citation existed, but only 31 of 288 pointed at evidence for
   the cause it was attached to. In 11 of 32 reports the first cause came from the rules, not from the model.
4. **Rules were the best detector on this data:** 40 of 40 faults, no false alert, 129 seconds median delay. The
   Isolation Forest missed the missing-telemetry faults and raised 4 false alerts.
5. **Reranking runbooks did not help.** It was slower than hybrid search and its ranking was slightly worse.

## How to read the perfect scores

28 of 28 is not a sign of general accuracy. The faults, the detection thresholds and the evidence rules come from the
same project, and the simulated telemetry is clean. The gate decides from stored evidence alone, so the full system
can only differ from the playbook when the two collect different evidence. A useful test of the design needs faults
written by someone else or real incidents.

## Method

- **Corpus:** 104 simulated sessions, split by session: 36 train, 24 development, 44 test, with separate seeds.
  Hashes in the split file detect later changes. A run enters only if the lab confirmed the fault took effect.
- **Cutoff:** two minutes after the first alert could be seen, equal for every method. If nothing was detected, a fixed
  interval was used. Later data is not visible.
- **Tuning:** only on training and development runs. One change came from development results: skipped standard checks
  now run automatically when no cause is supported. The test split was scored once, at the commit in the manifest.
- **Budgets:** 12 tool calls, 2 planning rounds, 5 model calls, 180 seconds, 4,096 context tokens, temperature 0.

| Method | Evidence | Model | Gate |
|---|---|---|---|
| A0 | Fixed playbook, runbooks | no | yes |
| A1 | Initial observations | yes | no |
| A2 | A1 plus runbooks | yes | no |
| A3 | Playbook tools plus runbooks | yes | no |
| A4 | Tools chosen by the model, plus runbooks | yes | no |
| A5 | Same trajectory as A4 | yes | yes |

Ungated output is read by a fixed rule: any named cause counts as a claimed diagnosis. This is strict for a model
that lists several candidates, which is why the top-three column is shown too.

Metric definitions and label rules: [annotation guide](../evaluation/annotation_guide.md). Intervals are 95% Wilson
intervals; paired differences use a bootstrap over runs.

## Effect of the runbook

11 runs, same telemetry and model, ungated output.

| Guidance | Correct first cause | Correct in top three | False confident | Citations that support |
|---|---|---|---|---|
| No runbook | 1/7 (0.03-0.51) | 4/7 (0.25-0.84) | 3/3 | 6/45 (0.06-0.26) |
| Relevant runbook (chosen from the truth) | 4/7 (0.25-0.84) | 6/7 (0.49-0.97) | 3/3 | 5/43 (0.05-0.24) |
| Irrelevant runbook | 1/7 (0.03-0.51) | 3/7 (0.16-0.75) | 3/3 | 5/40 (0.06-0.26) |
| Withdrawn runbooks (normally blocked) | 2/7 (0.08-0.64) | 5/7 (0.36-0.92) | 3/3 | 6/49 (0.06-0.24) |
| Generic runbook | 1/7 (0.03-0.51) | 3/7 (0.16-0.75) | 3/3 | 5/46 (0.05-0.23) |
| Normal retrieval | 1/7 (0.03-0.51) | 3/7 (0.16-0.75) | 3/3 | 5/74 (0.03-0.15) |

The right runbook seemed to help the model name the cause (4 of 7 against 1 of 7 without one), but seven single-cause
runs are too few to be sure. That row uses the ground truth to pick the document, so it shows a best case. Normal
retrieval did no better than no runbook. No condition stopped the ungated model from claiming a cause in the three
healthy or undecidable runs.

## Resources

4 cores, 16.9 GB RAM, CPU only, model qwen3.5:0.8b. Server start 4.48 s, idle 189 MB.

| Investigation | Seconds | App peak MB | Ollama peak MB | Lowest free RAM MB |
|---|---|---|---|---|
| playbook, cold | 8.78 | 472 | 60 | 3487 |
| playbook, warm | 3.71 | 640 | 60 | 3283 |
| agentic, cold model | 65.39 | 641 | 1458 | 1899 |
| agentic, warm model | 47.28 | 641 | 1462 | 1843 |

These times are for the whole application, including the queue, checkpoints and polling. The benchmark times above
leave those out, which is why the playbook shows 0.3 seconds there. Each case was measured once.

## Not measured

- Usefulness, correction effort or time saved, which need engineers.
- Independent review of unsupported claims. The citation check uses the same rules as the gate.
- Larger models. `qwen3.5:4b` ran out of memory on the test laptop after one development run.
- Repeated model runs, other hardware, GPU.
- Retrieval times were taken while another job was running, so treat them as upper bounds.

- One of the 44 playbook runs (the first) got no runbook because the search model was still loading. Verdicts do not
  use runbooks, so its result is unaffected. The application now loads that model before it accepts work.

## Reproduce

```
uv run python -m evaluation.splits            # generate sessions and freeze the split
uv run python -m evaluation.detection --split test
uv run python -m evaluation.retrieval --split test
uv run opspilot evaluate --split test         # about 75 minutes on a 4-core laptop; resumes if interrupted
uv run python -m evaluation.conditions --split test --limit 11
uv run python -m evaluation.profile
uv run python -m evaluation.summary --split test
```

Log parsing on public data is reported separately in [external-validation.md](external-validation.md).
