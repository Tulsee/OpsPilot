---
doc_id: pm-lab-payments-slowdown
revision: 1
status: approved
services: [payments, orders]
valid_from: 2026-11-10T00:00:00Z
valid_until: null
published_at: 2026-11-10T00:00:00Z
owner: lab-maintainer
source: approved-lab-postmortem
---
# Practice review: slow authorization calls

## What was observed
During a training exercise, orders latency rose while pool wait and query duration stayed at
baseline. The "call payments" span covered most of each slow request.

## What helped
Checking the most downstream abnormal service first avoided an unnecessary storage investigation.

## Limits of this review
The exercise used simulated services. Similar symptoms elsewhere may have a different cause.
