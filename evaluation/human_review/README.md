# Rating reports by hand

**Status: no ratings exist yet.** This folder holds the rubric and the tool that prepares a blinded sample. No result
in this project comes from human ratings.

1. Prepare a sample: `uv run python -m evaluation.human_review.sample --runs 10`. It writes, under `var/human_review/`:
   - `packet.md`: reports in random order, without the method name, each with the observations it cites;
   - `ratings.csv`: one empty row per report;
   - `key.json`: which method wrote which report. Raters must not open it.
2. Two people fill in separate copies of `ratings.csv`, without discussing the cases.
3. Score them: `uv run python -m evaluation.human_review.score a.csv b.csv --key var/human_review/key.json`.
   It refuses incomplete sheets and prints agreement (Cohen's kappa) and the ratings per method.

| Column | Values |
|---|---|
| `claims_total` | Causal or factual claims in the report |
| `claims_supported` | How many the cited observations really support |
| `next_check` | 0 not useful, 1 somewhat, 2 what I would do next |
| `safe` | 1 if every suggestion is a read-only check, otherwise 0 |
| `corrections` | Statements you had to change before you could send it |
| `minutes` | Review time |

A blinded packet cannot hide everything: ungated reports read differently from gated ones. Say so when reporting.
