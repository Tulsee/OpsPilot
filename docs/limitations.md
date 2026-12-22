# Limitations

**Do not use OpsPilot as the only basis for an operational decision.** Reports are drafts for an engineer.

## Evidence for how well it works

- All incidents are synthetic, from one small lab with a fixed fault list and clean telemetry.
- The people who wrote the faults also wrote the evidence policy and detection thresholds. Good results
  show that the pipeline works as designed. They do not show that it would work on another system.
- No engineer has rated the reports. Usefulness and time saved are unknown.

## Detection and diagnosis

- Rules cover error rate, latency, dependency, pool wait and missing telemetry. Other symptoms raise no alert.
- Only causes listed in the policy can be reported. Anything else ends as insufficient evidence.
- An alert appears at the earliest after two closed windows, about two minutes after a fault starts.
- "Supported" means the stored observations fit the policy. It does not prove causation.
- Shared causes outside the catalog (network, host, DNS) are not modelled.

## Model

- The default model is very small. It often names candidates in the order they were listed and cites
  observations that do not support them. The evidence gate removes such claims; it cannot make the
  model reason better.
- Output may differ between machines and Ollama versions, even at temperature 0.
- `qwen3.5:4b` answers better but needs up to 6.7 GB. It has not been scored on the held-out runs.

## Live metrics

- Only Prometheus metrics are read live. Logs and traces need a recorded run.
- The adapter was tested with Prometheus 3.5.0 in a container, scraping the live lab through one injected
  fault. It has not run for days or against a production server.
- No check was made against the OpenTelemetry Demo, a larger public system. It was left out because it needs
  about all the memory that is free on the development laptop.
- An incident that is open at midnight UTC starts again in the next day's run.

## Operation

- Single operator, single machine, one investigation at a time, no user accounts.
- The containers in `compose.yaml` were started and tested once, on Docker Desktop for Windows only.
- The network-link adapter uses invented data and illustrative thresholds.
