# 1. SQLite, embedded vector index and one worker

**Decision.** Use SQLite in WAL mode, an embedded Qdrant index and one investigation at a time.
A Qdrant server is optional (`QDRANT_URL`).

**Why.** The target is a laptop with 16 GB of RAM where the model needs most of the memory. One
operator does not need concurrent investigations.

**Cost.** No horizontal scaling. Moving to PostgreSQL needs a new engine setup, since the code
refuses other database URLs.
