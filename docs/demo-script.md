# Demo script (about six minutes)

A captioned 92-second recording of these steps, made with the fixed playbook: [demo.mp4](demo.mp4).

Prepare with `uv run opspilot demo --no-investigate`, then `uv run opspilot serve`. No internet or live
backend is needed. Everything shown is synthetic: say so at the start.

1. **Overview.** Explain the task: one place to see what failed and what evidence exists. Point at source
   coverage and freshness.
2. **Incidents.** Open the first one. Separate the symptom (slow gateway) from the suspected component (orders).
3. **Investigate.** Start it and follow the steps. In playbook mode this takes a few seconds; with the local
   model it takes about a minute on a CPU.
4. **Report.** Read the first cause, then open a cited observation. Show the value, reference value and time window.
5. **Alternatives and missing information.** Show what the report does not claim.
6. **Review.** Approve the draft and download the Markdown file.
7. **Second incident.** The storage signals are hidden here. Show that the report stays undecided and says
   what is missing.
8. **Evaluation page.** Show the baseline without a model next to the full system, and the limitations.
