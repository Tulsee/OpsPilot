# 7. One explicit state graph, not several chatting agents

**Decision.** An investigation is a LangGraph state graph with fixed steps, hard budgets and a checkpoint after every
step. The model fills in two of the steps.

**Why.** Every path is known in advance, loops end, and a restart continues from the last step. Human review is an
ordinary pause in the graph.

**Cost.** The model cannot invent a new procedure. State must stay serialisable, which limits what steps can pass on.
