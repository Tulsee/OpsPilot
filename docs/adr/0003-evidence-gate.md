# 3. A deterministic gate decides what a report may claim

**Decision.** Model output is a proposal. A YAML policy over stored observations decides whether a
cause is supported, plausible, conflicting or unsupported.

**Why.** Small local models name plausible causes without support and copy numbers wrongly. The gate
makes every claim traceable, and it also serves as the baseline without a model.

**Cost.** Only listed causes can be reported. The policy was written by people who know the lab
faults, so results on this lab say little about unfamiliar systems.
