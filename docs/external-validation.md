# External check: log templates on public samples

The incident benchmark uses only synthetic data. This separate check runs the redaction and log-template
code on three public 2,000-line samples from [Loghub](https://github.com/logpai/loghub).
It measures log parsing only. These samples have no incident causes, so nothing here supports a claim
about diagnosis.

Reproduce with `uv run python -m evaluation.external`. Files are downloaded to a git-ignored folder,
checked against fixed hashes and not redistributed.

| Sample | True templates | Mined templates | Grouping accuracy | New-template flags in second half | Truly new |
|---|---|---|---|---|---|
| HDFS | 14 | 19 | 0.809 | 7 of 1000 | 3 |
| BGL | 120 | 877 | 0.503 | 834 of 1000 | 704 |
| OpenSSH | 27 | 24 | 0.925 | 2 of 1000 | 2 |

Grouping accuracy is the share of messages whose mined group holds exactly the messages of their true
group.

## What this showed

- **A defect, now fixed.** The rule that redacts card-like numbers also hit signed HDFS block IDs and
  swallowed the following space. HDFS grouping accuracy was 0.011 before the fix. A regression test covers it.
- **BGL does not work well.** The miner keeps codes such as `core.2275` intact, because in the lab a code
  like `HTTP_503` carries meaning. On BGL this creates hundreds of one-off templates.
- **"Unknown template" is not an anomaly signal on BGL.** It flagged all 143 alert lines, but also 763 of
  929 held-out normal lines.

The settings were not tuned on these samples. Another log source needs its own masking rules.
Logs that are not in the lab's format also need an adapter to become log records.

Source: J. Zhu, S. He, P. He, J. Liu, M. R. Lyu, *Loghub: A Large Collection of System Log Datasets for
AI-driven Log Analytics*, ISSRE 2023. https://arxiv.org/abs/2008.06448
