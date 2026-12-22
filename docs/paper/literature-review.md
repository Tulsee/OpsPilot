# Literature review

Working notes behind the paper draft. For each entry I read the abstract or publication page, not always the full text.
Check the original before quoting a number. This is a focused review, not a systematic one, so it cannot prove
that nobody has done something.

## Finding anomalies

- **Drain** (He et al., ICWS 2017, [doi:10.1109/ICWS.2017.13](https://doi.org/10.1109/ICWS.2017.13)) groups log
  messages into templates online with a fixed-depth tree. OpsPilot uses its Drain3 implementation.
- **DeepLog** (Du et al., CCS 2017, [paper](https://users.cs.utah.edu/~lifeifei/papers/deeplog.pdf)) models log
  sequences with an LSTM and rebuilds workflows to help diagnosis.
- **Log-based Anomaly Detection with Deep Learning: How Far Are We?** (Le and Zhang, ICSE 2022,
  [arXiv:2202.04301](https://arxiv.org/abs/2202.04301)) re-evaluates five deep models on four datasets. Results depend
  strongly on training selection, grouping, class balance and noise. This is why OpsPilot splits by whole session.

## Locating root causes from telemetry

- **MicroRank** (Yu et al., WWW 2021, [doi:10.1145/3442381.3449905](https://doi.org/10.1145/3442381.3449905)) ranks
  services behind latency problems from traces, using PageRank and spectrum analysis.
- **RCAEval** (Pham et al., [arXiv:2412.17015](https://arxiv.org/abs/2412.17015)) offers 735 failure cases from three
  systems with 11 fault types and fifteen baselines.
- **Rethinking the Evaluation of Microservice RCA** (Fang et al., [arXiv:2510.04711](https://arxiv.org/abs/2510.04711))
  reports that simple rules match or beat published models on four public benchmarks, because the faulty service
  usually shows the strongest symptom. On their 1,430 harder cases, mean top-1 accuracy of 11 methods is 0.21.

The last paper matters most here. Our own lab shares the weakness it describes, and our rule-based playbook also
reaches a perfect score.

## Language models and agents for incidents

- **RCACopilot** (Chen et al., EuroSys 2024, [arXiv:2305.15778](https://arxiv.org/abs/2305.15778)) collects
  diagnostics with predefined handlers, then a model predicts a cause category. Reported accuracy is up to 0.766 on a
  year of Microsoft incidents.
- **Exploring LLM-based Agents for Root Cause Analysis** (Roy et al., FSE 2024 industry track,
  [arXiv:2403.04123](https://arxiv.org/abs/2403.04123)) finds a ReAct agent competitive with strong retrieval
  baselines, with higher factual accuracy.
- **RCAgent** (Wang et al., CIKM 2024, [arXiv:2310.16340](https://arxiv.org/abs/2310.16340)) runs an internally hosted
  model with tools at Alibaba Cloud, partly for privacy.
- **OpenRCA** (Xu et al., ICLR 2025, [project](https://microsoft.github.io/OpenRCA)) has 335 failures and 68 GB of
  telemetry. The best agent in the paper solves 11.34% of them.
- **AIOpsLab** (Chen et al., [arXiv:2501.06706](https://arxiv.org/abs/2501.06706)) deploys live microservices, injects
  faults and lets agents act on them.
- **OpsAgent** ([arXiv:2510.24145](https://arxiv.org/abs/2510.24145)) uses a 14B model as its reasoning core.
- **Think Locally, Explain Globally** ([arXiv:2601.17915](https://arxiv.org/abs/2601.17915)) lets a deterministic
  controller manage traversal and stopping while the model reasons over small neighbourhoods. It is the closest
  design we found to a rule-controlled agent.
- **eARCO** ([arXiv:2504.11505](https://arxiv.org/abs/2504.11505)) fine-tunes small models on more than 180,000 past
  incidents.

## Agents, retrieval, citations and abstention

- **ReAct** (Yao et al., ICLR 2023, [arXiv:2210.03629](https://arxiv.org/abs/2210.03629)) interleaves reasoning and tool
  use.
- **Reciprocal rank fusion** (Cormack et al., SIGIR 2009,
  [doi:10.1145/1571941.1572114](https://doi.org/10.1145/1571941.1572114)) is the fusion rule in our hybrid search.
- **The Power of Noise** (Cuconasu et al., SIGIR 2024, [arXiv:2401.14887](https://arxiv.org/abs/2401.14887)) shows that
  high-ranked documents that do not answer the question hurt a model. Our controlled runbook conditions ask a similar
  question for incident guidance.
- **ALCE** (Gao et al., EMNLP 2023, [arXiv:2305.14627](https://arxiv.org/abs/2305.14627)) measures whether cited
  passages support the statements that cite them. On ELI5, even the best models lack full support half of the time.
- **Know Your Limits** (Wen et al., TACL 2025, [doi:10.1162/tacl_a_00754](https://doi.org/10.1162/tacl_a_00754)) surveys
  when and how models decline to answer.

## What seems less covered

Public benchmarks mostly score whether the right cause was named. We found few that also score claims made on healthy
or undecidable cases, and few that separate the model's contribution from the rules around it. Very small models on a
laptop CPU are also rarely measured. This is a gap in what we read, not a proven gap in the field.
