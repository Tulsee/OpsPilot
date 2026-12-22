# 9. Ground truth never reaches the application

**Decision.** Fault labels live in `data/truth` and `lab/scenarios`. Only the evaluation code reads them. Runs carry
opaque IDs, and a test fails if the application imports or reads either place.

**Why.** A leaked label would make every benchmark number meaningless.

**Cost.** Evaluation needs its own loading and scoring code, and debugging a wrong diagnosis takes one more step.
