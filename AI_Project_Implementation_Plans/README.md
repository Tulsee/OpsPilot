# Local AI Project Portfolio — Ten full implementation plans

**Planning date: 22 December 2026**  
Prepared for a software developer / MSc Data Science & Computational Intelligence profile with experience in ERP, ISP operations, RAG, evaluation, local AI and data quality.

## How to use this pack

1. Read [the shared engineering guide](00_Shared_Engineering_Guide.md) for environment setup, local hardware constraints, reusable architecture, privacy, security, testing, experiments and release practices.
2. Select one project below. Copy its Markdown specification into a new Git repository as `IMPLEMENTATION_PLAN.md`, and retain a copy of the shared guide beside it. The original OpsPilot guide is preserved unchanged.
3. Create issues from the project's roadmap, begin with the deterministic vertical slice and gold test fixture, and then add ML, RAG or agents only after the basic workflow works. Each plan describes the finished application, architecture, stack, data sources/schemas, pipelines, implementation steps, API/UI, tests, evaluation, research directions and acceptance criteria. Illustrative snippets and CLI targets must be implemented and tested; they are not a runnable project.
4. Start with the CPU profile; enable GPU/model inference only after profiling. Work on one project at a time. Data collection and model downloads may require internet even though private processing is local.

## Project library

| # | Implementation plan | Domain | Hardware | Suggested full portfolio schedule | Approx. words |
|---:|---|---|---|---|---:|
| 01 | [OpsPilot](01_OpsPilot.md) | AIOps, ML, RAG and agents | Low; CPU fallback | 10 weeks | 21,159 |
| 02 | [DataPilot](02_DataPilot.md) | Text-to-SQL, analytics and agents | Low; CPU fallback | 8 weeks | 2,925 |
| 03 | [NepDoc AI](03_NepDoc_AI.md) | OCR, computer vision and NLP | CPU printed OCR; optional GPU training | 10 weeks | 2,616 |
| 04 | [NepSearch](04_NepSearch.md) | Multilingual IR and NLP | CPU; optional GPU | 9–10 weeks | 2,434 |
| 05 | [NetSense](05_NetSense.md) | Forecasting and anomaly detection | CPU | 7 weeks | 2,448 |
| 06 | [StockMind](06_StockMind.md) | Forecasting and optimization | CPU | 7 weeks | 2,384 |
| 07 | [TrustRAG Lab](07_TrustRAG_Lab.md) | RAG reliability evaluation | Low; CPU fallback | 7–8 weeks | 2,448 |
| 08 | [DataGuard](08_DataGuard.md) | Data quality and agents | CPU; optional LLM | 6 weeks | 2,449 |
| 09 | [PolicyWatch](09_PolicyWatch.md) | Temporal RAG and document comparison | CPU; optional LLM | 7–8 weeks | 2,490 |
| 10 | [HealthNav](10_HealthNav.md) | Trustworthy multilingual service retrieval | CPU; optional LLM | 7–8 weeks | 2,848 |

## Recommended development order

**Flagship industry track:** OpsPilot first, then DataPilot, then NetSense or StockMind. This combines application engineering, local agents, data science and measurable operational workflows. If you want a smaller initial project, implement DataGuard as a six-week portfolio project before tackling the more complex OpsPilot.

**Research / PhD track:** NepSearch and TrustRAG Lab are the most directly aligned with multilingual retrieval, retrieval reliability and controlled evaluation. NepDoc AI and HealthNav are possible applied research extensions, but real-world validation requires authorized data and, for healthcare, expert review.

**CPU-only track:** NetSense, StockMind and DataGuard's deterministic core. NepSearch retrieval and PolicyWatch document versioning also have CPU-only implementations. No need to use a GPU merely to make a project AI-related.

Do not try to finish ten projects concurrently. A practical target is to complete three flagship projects with measured results, working demos and reproducible experiments, and keep the other specifications for future development. The week schedules are planning estimates, not promises, and assume regular development time. Some tasks (especially human annotation, data approval, handwriting research and clinical review) can take much longer.

## Common completion checklist

- [ ] Confirm hardware, data access, licenses, privacy and security boundaries.
- [ ] Create repository, lock dependencies and establish a small deterministic fixture.
- [ ] Implement data ingestion, validation, versioning and baseline.
- [ ] Add project-specific model/retrieval/agent only after baseline tests pass.
- [ ] Implement API, UI, evidence/lineage, safe fallback and human review as applicable.
- [ ] Freeze independent test data, run evaluations, compare baselines and measure actual hardware use.
- [ ] Release sanitized/synthetic demo, README, environment, tests, metrics and limitations.

## Assumptions and limits

Target hardware is assumed to be 16 GB RAM and a 4 GB GPU (exact hardware unknown); no paid LLM API is required. Several plans can run entirely on CPU. Plans are not already-developed applications or experimentally validated research. All synthetic results, examples and numerical goals are illustrative. Source documentation was selected and key dataset/model sources checked during planning; re-check actual current versions, compatibility, terms and source access when starting each repository. Original OpsPilot plan is more extensive than the nine new plans; the new guides intentionally share common engineering material rather than duplicate it ten times. Research titles are candidates, not novelty or publication guarantees. Never use private employer data, patient information or personal identification documents without appropriate authorization and safeguards.
