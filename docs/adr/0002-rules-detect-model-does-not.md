# 2. Transparent rules detect; other detectors are compared offline

**Decision.** Static rules with per-service references raise alerts. Robust statistics and an
Isolation Forest exist for comparison only.

**Why.** On development runs the rules found every fault with no false alert. The forest added false
windows without finding more.

**Cost.** Rules know only the listed symptoms. A new kind of fault that leaves those signals alone
will not raise an alert.
