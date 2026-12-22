# Evidence-Grounded Agentic Incident Investigation with Small Local Language Models: A Controlled Evaluation of Tool Use, Retrieval, and Abstention

**Draft. Not peer reviewed, not submitted.** All numbers come from `evaluation/results/`.

## Abstract

Language-model agents are proposed for finding the cause of software incidents, but they often sound certain without
grounds. We study a design in which a very small local model (0.8 billion parameters, laptop CPU) may choose read-only
telemetry tools and suggest causes, while fixed rules decide which causes the stored observations support. On 44
held-out simulated incidents from a three-service lab, the model without the rules named the right first cause in 4 of
28 single-cause runs and claimed a cause in all 12 healthy or undecidable runs. With the rules it reached 28 of 28 and
0 of 12. A fixed playbook with the same rules and no model did equally well, about 100 times faster. In this setting the
evidence rules, not the model, account for the result. In an exploratory follow-up on 11 development runs, a 4B model named
the right cause in 6 of 7 cases without the rules, but still claimed a cause in all 3 healthy or undecidable runs. The faults and the rules share an author, so the perfect scores
do not carry over to other systems.

## 1. Introduction

During an incident an engineer collects metrics, logs, traces and recent changes, forms explanations and rejects most
of them. A language model could do part of this work. Two problems stand in the way. Telemetry is often too sensitive to
send to an outside service, and a fluent wrong diagnosis can cost more time than no diagnosis.

We ask:

1. Does a small local model improve diagnosis over a fixed playbook that sees the same telemetry?
2. What do adaptive tool choice, runbook retrieval and an evidence gate each contribute?
3. How often does each variant claim a cause when the evidence does not allow one?
4. What does this cost on an ordinary laptop?

We contribute an open benchmark with label-checked simulated faults, a controlled comparison of six variants at the
same evidence cutoff, and a negative result about a very small model, with a first check of larger ones.

## 2. Related work

The [literature review](literature-review.md) has the full list and links.

**Root-cause analysis from telemetry.** MicroRank ranks services from traces. RCAEval collects 735 failure cases and
fifteen baselines. Fang et al. show that simple rules match published methods on four public benchmarks, because the
faulty service usually shows the strongest symptom.

**Language models for incidents.** RCACopilot predicts cause categories from diagnostics gathered by fixed handlers. Roy
et al. and RCAgent study tool-using agents. OpenRCA and AIOpsLab provide benchmarks; the best agent in the OpenRCA paper
solves 11.34% of its cases. Graph-guided investigation (arXiv:2601.17915) also gives control to a deterministic program.

**Citations and abstention.** ALCE measures whether cited passages support a statement. Wen et al. survey abstention.
Cuconasu et al. show that prominent but unhelpful documents hurt a model.

**Gap.** In the work we read, scores mostly cover cases that have an answer. We also score healthy and undecidable cases
and separate the model's contribution from that of the rules. We make no claim to be first.

## 3. System

OpsPilot stores telemetry in SQLite and opens an incident when windows breach a detector's limits. An investigation is
a bounded graph: collect observations, retrieve runbooks, let the model request tools, propose causes, verify, report.

**Evidence contract.** Every tool result becomes an immutable observation with an ID, time window, unit, sample count
and digest. Nothing after the cutoff is visible. Reports refer to IDs only.

**Constrained model.** The model returns JSON that must match a schema. It can choose among typed, read-only tools. It
has at most 12 tool calls, 2 planning rounds, 5 model calls and 180 seconds. Log text is redacted and marked as data.

**Evidence gate.** A versioned policy lists what each cause needs and what contradicts it. The gate computes support from
stored observations, drops unsupported suggestions, adds supported causes the model missed, and returns one of:
supported hypothesis, several plausible causes, insufficient evidence, no anomaly. An engineer must approve a report.

## 4. Data

A simulator produces 14 minutes of metrics, logs, spans and change events for three services per session. There are
eleven scenarios: two healthy ones (normal traffic, a harmless traffic rise), seven single causes, one with two
overlapping causes, and one where the decisive signal is missing.

Labels come from the injected fault. A session is admitted only if the lab confirms the fault took effect. We generated
104 sessions and split them whole: 36 training, 24 development, 44 test, with separate seeds. Detector thresholds,
prompts and rules were chosen on the first two groups. File hashes expose later edits.

## 5. Method

| Variant | Observations | Runbooks | Model | Gate |
|---|---|---|---|---|
| A0 | fixed playbook | yes | no | yes |
| A1 | first observations | no | yes | no |
| A2 | first observations | yes | yes | no |
| A3 | fixed playbook | yes | yes | no |
| A4 | chosen by the model | yes | yes | no |
| A5 | same run as A4 | yes | yes | yes |

All variants see data up to two minutes after the first alert. The model is qwen3.5:0.8b at temperature 0 with a 4,096
token context, on a 4-core laptop CPU with 16.9 GB RAM. An abstention on an answerable case counts as wrong. Ungated
output that names any cause counts as a claimed diagnosis. We report counts with 95%
Wilson intervals and paired bootstrap intervals over runs. The run is the independent unit.

Before scoring, we fixed the variants, budgets, prompts and metrics. The main results are the first
scoring of the test split. A second scoring with the same settings measures repeatability only.

## 6. Results

![Correct first cause and unfounded claims per variant](../images/evaluation/quality.svg)

**Diagnosis.** A0 and A5 were right in 28 of 28 single-cause runs (0.88-1.00). A1 to A4 were right in 4 or 5 of 28. The
paired gain of A5 over A4 is +0.857 (0.714 to 0.964). A5 and A0 do not differ on any run.

**Unfounded claims.** A1 to A4 claimed a cause in 12 of 12 healthy or undecidable runs. A0 and A5 did so in none
(0.00-0.24).

**Citations.** In A4, 287 of 288 cited IDs existed, but only 31 supported the cause they were attached to. Checking that
a citation exists would therefore have caught almost nothing.

**Tools and runbooks.** Neither adding runbooks (A2 against A1) nor adaptive tools (A4 against A3) changed first-cause
accuracy clearly; every interval includes zero. In a separate experiment on 11 runs, a runbook picked with knowledge of
the answer raised it from 1 of 7 to 4 of 7. Normal retrieval did not.

**Repeatability.** A second full run gave the same first cause and verdict for A0 and A5 in all 44 runs. A2 to A4
changed their first cause in 1 to 3 runs and their list of causes in 15 to 19, at temperature 0. Correct first causes
stayed at 4 or 5 of 28 for A1 to A4, and false confident claims at 12 of 12.

**Cost.** Median time was 0.29 seconds for A0 and 34.5 for A5, with a 95th percentile of 89 seconds. In the repeat
A5 took 26.5 and 49 seconds.

![Accuracy against time](../images/evaluation/quality-vs-latency.svg)

**Detection.** Static rules found 40 of 40 faults without a false alert, with a median delay of 129 seconds. An Isolation
Forest missed four and raised four false alerts.

**Larger models (exploratory, development runs).** On 20 fixed prompts, correct first causes rose from 2 of 8 with the
0.8B model to 3 of 8 (1.7B), 7 of 8 (qwen3 4B) and 8 of 8 (qwen3.5 4B). Most citations still did not support the named
cause: 20 of 67 did for the best model. In 11 complete runs the ungated qwen3.5 4B was right in 6 of 7 cases with adaptive
tools and 7 of 7 with playbook tools, and claimed a cause in 3 of 3 healthy or undecidable runs with both. The gate
removed those claims. Peak model memory was 6.7 GB against 2.4 GB.

**Supervised baseline (exploratory).** A random forest trained on 36 labelled sessions was right in 24 of 28 test runs. It
claimed a cause in all four undecidable runs and mislabelled 15 of 18 runs whose fault family it had not seen.

## 7. Error analysis

- **Collapse to one answer.** In A4 the first cause was slow payments in 36 of 44 runs and payment errors in the other
  8, whatever the fault was. Being right in 1 of 7 scenarios is what a fixed answer would give.
- **Citations as decoration.** The model attached real observation IDs to causes that they do not support.
- **Wrong numbers.** In A4, 7 of 23 numbers in explanations did not match an observation.
- **Missed causes.** In 11 of 32 A5 reports with a cause, the first one was added by the rules.
- **Schema failures** were rare: every run finished, and none fell back to the playbook.

## 8. Threats to validity

- **Shared authorship.** The same project wrote faults, thresholds and rules. This favours A0 and A5 and is the most
  important limit of the study.
- **Synthetic data.** Three services, eleven scenarios, clean signals. Real incidents are messier, and causes outside the
  catalogue cannot be named at all.
- **Few runs.** Four test runs per scenario. Runs of one scenario differ by seed and settings, not in kind.
- **One model on the held-out runs, one machine.** Larger models did better on development runs, which are few and were
  already known to us. Their held-out performance is not measured.
- **Citation support** is judged by the rules of the gate, so it is not an independent measure. No human rated the reports.
- **Reading of ungated output.** Counting any named cause as a claim is strict for a model that lists several candidates.
  The top-three accuracy of A4 is 16 of 28.

## 9. Responsible use and reproducibility

OpsPilot is an aid for engineers. It cannot change a system, and its reports need approval. A supported hypothesis is not
a proven cause.

Code, scenarios, seeds, prompts, raw predictions and scoring scripts are in the repository under the MIT licence. The
commands are in [evaluation.md](../evaluation.md#reproduce).

## 10. Conclusion

With a 0.8B model on a laptop, rules over stored evidence did the diagnostic work. A 4B model could name causes by itself,
but did not hold back when there was nothing to name. The next useful experiment is the same comparison on incidents that
others have written, with held-out runs for the larger models and with human raters.
