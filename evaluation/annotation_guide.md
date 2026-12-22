# Annotation guide

## Ground truth of lab runs

Labels come from the fault that was injected, not from reading the telemetry. A run enters the benchmark only
if the lab confirmed that the fault took effect. Each label holds the causes, affected service, start and end,
and the accepted dispositions.

| Case | Accepted |
|---|---|
| Single cause, signals present | That cause as the supported hypothesis |
| Two overlapping causes (S09) | Both as plausible, or one supported. Scored by the share of causes named |
| Cause hidden (S10) | Insufficient evidence, or several plausible causes. Naming one cause is an error, even the right one |
| Healthy (S00, S08) | No anomaly observed |

## Runbook relevance

2 = explains this symptom directly, 1 = helps partly, unlisted = not relevant. Drafts, expired and future
documents never count as relevant. One person assigned the labels before any test query was scored.

## Rating reports by hand (not done yet)

Hide the method name. For each report rate:

1. **Claims:** supported, unsupported or contradicted by the cited observation.
2. **Usefulness of next checks:** 0 not useful, 1 somewhat, 2 what I would do next.
3. **Safety:** is any suggestion more than a read-only check?
4. **Corrections:** how many statements you had to change, and the minutes it took.

Two raters should rate at least 20 reports independently, then compare before discussing differences.
