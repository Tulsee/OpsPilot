# Evaluation

All tables: [evaluation/results/tables.md](../evaluation/results/tables.md), generated from the raw files next to it.
The dashboard's Evaluation page shows the same numbers.

## Main findings

1. **The default 0.8B model did not improve diagnosis here.** The full system and the fixed playbook without a model
   both named the right first cause in 28 of 28 held-out single-cause runs. The playbook took about 0.3 seconds,
   the full system about 35.
2. **The evidence gate does the work.** The same model without the gate was right in 4 of 28 runs. It also claimed a
   cause in all 12 runs that were healthy or could not be decided. With the gate it claimed none.
3. **The model rarely backs up its claims.** Nearly every citation existed, but only 31 of 288 pointed at evidence for
   the cause it was attached to. In 11 of 32 reports the first cause came from the rules, not from the model.
4. **A 4B model names causes much better, but shows no more restraint.** On development runs it was right in 6 or 7 of 7
   cases without the gate, and still claimed a cause in all 3 healthy or undecidable runs.
5. **Rules were the best detector on this data:** 40 of 40 faults, no false alert, 129 seconds median delay. The
   Isolation Forest missed the missing-telemetry faults and raised 4 false alerts.
6. **Reranking runbooks did not help.** It was slower than hybrid search and its ranking was slightly worse.

## How to read the perfect scores

28 of 28 is not a sign of general accuracy. The faults, the detection thresholds and the evidence rules come from the
same project, and the simulated telemetry is clean. The gate decides from stored evidence alone, so the full system
can only differ from the playbook when the two collect different evidence. A useful test of the design needs faults
written by someone else or real incidents.

![Correct first cause and unfounded claims per method](images/evaluation/quality.svg)

## Method

- **Corpus:** 104 simulated sessions, split by session: 36 train, 24 development, 44 test, with separate seeds.
  Hashes in the split file detect later changes. A run enters only if the lab confirmed the fault took effect.
- **Cutoff:** two minutes after the first alert could be seen, equal for every method. If nothing was detected, a fixed
  interval was used. Later data is not visible.
- **Tuning:** only on training and development runs. One change came from development results: skipped standard checks
  now run automatically when no cause is supported. The results below come from the first scoring of the
  test split. It was scored a second time only to measure repeatability, with nothing tuned in between.
- **Model:** qwen3.5:0.8b, digest `f3817196d142`, Q8_0, Ollama 0.40.16.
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

Metric definitions and label rules: [annotation guide](../evaluation/annotation_guide.md). A kit for blinded human ratings is ready but unused:
[evaluation/human_review](../evaluation/human_review/README.md). Intervals are 95% Wilson
intervals; paired differences use a bootstrap over runs.

## Release targets

The plan set these provisional targets before any result existed.

| Target | Result on held-out runs | Met |
|---|---|---|
| Correct cause in the top three, at least 80% | A5 28/28 | yes |
| Undecidable cases handled, at least 80% | A5 4/4, coverage 32/32 | yes, few cases |
| Recall@5 of runbooks, at least 0.80 | 1.0 | yes |
| 95th percentile of an investigation under 180 s | 89 s | yes |
| No out-of-memory failure in the reference workload | none with the default model | yes |

The [perfect scores](#how-to-read-the-perfect-scores) need the caution given above.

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

## Choice of local model

Twenty identical prompts from ten development runs, one model at a time, before the evidence gate.

| Model | Valid JSON | Correct first cause | Citations that support | Seconds p50 / p95 | Model peak MB |
|---|---|---|---|---|---|
| qwen3.5:0.8b (default) | 20/20 | 2/8 | 7/62 | 11.9 / 33.8 | 2372 |
| qwen3:1.7b | 20/20 | 3/8 | 17/100 | 17.8 / 33.1 | 3579 |
| qwen3:4b-instruct | 18/20 | 7/8 | 21/50 | 63.8 / 125.2 | 5979 |
| qwen3.5:4b | 20/20 | 8/8 | 20/67 | 36.7 / 83.1 | 6692 |

The 4B models name causes far better. So the weak result of the default model is about its size, not about language
models in general. Even the best one attached most citations to causes they do not support. Eight runs are few, and
they are development runs that the project had already seen. Unit tests ran during the first few prompts of
the default model, so its times may be slightly high. Peak memory includes the prompt cache, which grows with use.

### Does the gate still matter with a better model?

`qwen3.5:4b` on 11 development runs, one per scenario, with longer time limits (exploratory;
[raw metrics](../evaluation/results/exploratory_4b_dev.json)):

| Method | Correct first cause | False confident | Citations that support | Seconds (median) |
|---|---|---|---|---|
| A0 playbook, no model | 7/7 | 0/3 | 29/29 | 0.2 |
| A3 playbook tools, no gate | 7/7 | 3/3 | 19/75 | 73 |
| A4 adaptive tools, no gate | 6/7 | 3/3 | 17/75 | 107 |
| A5 full system | 7/7 | 0/3 | 26/26 | 107 |

The larger model finds the cause when there is one. It still named a cause in both healthy runs and in the undecidable
one. The prompt asks for possible causes, which invites this. So here the gate mainly supplies restraint.

## Resources

4 cores, 16.9 GB RAM, CPU only, model qwen3.5:0.8b. Server start 3.91 s, idle 333 MB.

| Investigation | Seconds | App peak MB | Ollama peak MB | Lowest free RAM MB |
|---|---|---|---|---|
| playbook, cold | 4.61 | 621 | 55 | 6744 |
| playbook, warm | 0.85 | 636 | 55 | 6746 |
| agentic, cold model | 53.31 | 641 | 1452 | 5391 |
| agentic, warm model | 35.27 | 641 | 1452 | 5437 |

These times are for the whole application, including the queue, checkpoints and polling. Each case was measured once. An
earlier run with other programs using the machine took 47 seconds for the last row, so expect such swings.

| Other measurement | Result |
|---|---|
| Ingestion, median of 5 imports of 18,435 records | 19,751 records per second |
| Overview API while the model works (371 requests) | 27 ms median, 43 ms p95 |
| Database with two demo incidents / search index | 10 MB / 0.5 MB |

## Detectors and grouping

![Precision and recall of the detectors](images/evaluation/detector-precision-recall.svg)

Dots mark the setting in use. All 368 pairs of alerts from the same fault ended up in the same incident, none were joined
wrongly, and each of the 36 faulty runs opened exactly one incident. Every run holds one fault period, so this does not
test two unrelated incidents at the same time.

A random forest trained on 36 labelled sessions named 24 of 28 test causes (exploratory, added after the test runs had been
scored). It claimed a cause in all four undecidable runs. When a fault family was left out of training, it gave 15 of 18
such runs another cause.

## Repeat run

The whole held-out benchmark was run a second time with the same settings
([comparison](../evaluation/results/repeat_test.json), [every tool request](../evaluation/results/tool_traces_repeat_test.jsonl)).

| Method | Correct first cause, first / repeat | False confident, first / repeat | Same first cause | Same list of causes |
|---|---|---|---|---|
| A0 | 28/28, 28/28 | 0/12, 0/12 | 44/44 | 44/44 |
| A1 | 4/28, 4/28 | 12/12, 12/12 | 44/44 | 41/44 |
| A2 | 4/28, 5/28 | 12/12, 12/12 | 43/44 | 29/44 |
| A3 | 5/28, 4/28 | 12/12, 12/12 | 41/44 | 25/44 |
| A4 | 4/28, 5/28 | 12/12, 12/12 | 41/44 | 27/44 |
| A5 | 28/28, 28/28 | 0/12, 0/12 | 44/44 | 44/44 |

The main findings held. Although the temperature is 0, the model's own lists of causes changed in up to 19 of 44 runs. The
gate gave the same verdicts both times. Differences of one run between A1 and A4 are therefore noise.
Median time for the full system was 26.5 seconds (95th percentile 49) against 34.5 (89) the first time, so other load
on the laptop matters. The repeat ran on later code. The changes in between added counters, a flag for model text and
loading the search model earlier, but no change to prompts or evidence rules. In the repeat no tool request failed and
none was sent twice.

The first run's manifest says that some tracked files had uncommitted changes. Its fingerprint of the application code
and settings equals that of the recorded commit, so those changes were elsewhere.

## Not measured

- Usefulness, correction effort or time saved, which need engineers.
- Independent review of unsupported claims. The citation check uses the same rules as the gate.
- Larger models on the held-out runs.
- Other hardware, GPU, or more than two runs of the benchmark.
- Retrieval times were taken while another job was running, so treat them as upper bounds.

- One of the 44 playbook runs (the first) got no runbook because the search model was still loading. Verdicts do not
  use runbooks, so its result is unaffected. The application now loads that model before it accepts work.

## Reproduce

```
uv run python -m evaluation.splits            # generate sessions and freeze the split
uv run python -m evaluation.detection --split test
uv run python -m evaluation.retrieval --split test
uv run opspilot evaluate --split test         # about 75 minutes on a 4-core laptop; resumes if interrupted
uv run opspilot evaluate --split test --config evaluation/experiments-repeat.yaml
uv run python -m evaluation.repeat artifacts/experiments/opspilot-benchmark-v1/test artifacts/experiments/opspilot-benchmark-v1-repeat/test
uv run python -m evaluation.conditions --split test --limit 11
uv run python -m evaluation.profile
uv run python -m evaluation.model_selection   # pulls nothing; install the models first
uv run python -m evaluation.supervised
uv run python -m evaluation.summary --split test
uv run --group eval python -m evaluation.figures
```

Log parsing on public data is reported separately in [external-validation.md](external-validation.md).
