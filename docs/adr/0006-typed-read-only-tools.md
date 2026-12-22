# 6. Ten typed, read-only tools instead of free queries

**Decision.** The model can only request tools from a closed list with validated arguments. The server sets the
incident scope, time window, cutoff and result size. There is no shell, free SQL or URL access.

**Why.** Logs and runbooks are untrusted text. If they talk the model into something, the worst result is a wasted
read-only query. Fixed tools can also be audited and repeated.

**Cost.** Questions outside the ten tools cannot be answered, and a new source needs code.
