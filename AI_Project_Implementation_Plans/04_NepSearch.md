# NepSearch — Multilingual and code-mixed Nepali information retrieval

**Full implementation plan | Cross-lingual retrieval, robust NLP, hybrid search and research benchmark**

Proposed project dated 22 December 2026. Designed for CPU embedding inference and optional 4 GB VRAM, no large-model training. Read [shared engineering guide](00_Shared_Engineering_Guide.md). Strong research fit with information retrieval, hybrid ranking, reliability evaluation and low-resource language AI. The core contribution is a controlled, human-labelled retrieval benchmark and a usable search application, not another generative chatbot.

## 1. Problem, use cases and scope

Users may express the same information need in English, Devanagari Nepali, Romanized Nepali or code-mixed Nepali–English. Existing multilingual embedding models may not represent all variants equally well, especially informal spellings and mixed script. NepSearch retrieves English documents from equivalent queries, quantifies degradation across language variants and optionally searches a bilingual corpus as a separate track. Primary task: given a query, return ranked passages and document links with reliable provenance. Optional answer generation is strictly downstream; retrieval metrics must be measured before introducing RAG.

Example equivalent intent: "Which documents are required to apply for a passport?" / "राहदानीको लागि आवेदन दिन कुन कागजात चाहिन्छ?" / "Passport ko lagi apply garna kun kagajat chahinchha?" / "Passport apply गर्न कुन documents चाहिन्छ?" All variants ask for requirements, not the process in general. Annotators must verify semantic equivalence, not merely translation similarity. Use official documents as corpus, but application does not give authoritative administrative or legal advice or claim current rules without version checks.

| Release | Functionality |
|---|---|
| MVP | 300–1,000 English public documents, lexical and one dense baseline, UI with results and language filters, 50–100 intents |
| V1 | 1,000–5,000 documents if feasible, 200–500 unique intents with four variants, relevance labels, normalization/transliteration and fusion experiments |
| V2 | Bilingual track, multilingual reranker, optional evidence-gated QA and selective retrieval fine-tuning |

Non-goals: machine translation product, huge web crawl, training an LLM, asserting broad Nepali NLP superiority from a single benchmark, storing user identities. Use open/public authorized data and privacy-conscious query logging.

## 2. Architecture and stack

```mermaid
flowchart LR
 A[Public corpus snapshot] --> B[Parse and passage index]
 B --> C[BM25 index]
 B --> D[Embedding index]
 Q[Query] --> N[Unicode normalize and script detect]
 N --> T[Original plus optional transliteration candidates]
 T --> C
 T --> D
 C --> F[Weighted RRF]
 D --> F
 F --> R[Optional multilingual rerank]
 R --> U[Ranked passages with links]
 U --> E[Offline evaluation]
```

Python, BeautifulSoup or trafilatura for HTML, PyMuPDF for permitted PDFs, Unicode `unicodedata` and `regex`, rank-bm25 or a lexical engine, NumPy/FAISS or Qdrant, Sentence Transformers, CPU PyTorch, scikit-learn, `ir-measures` or `pytrec_eval`, FastAPI, SQLite and Streamlit/React. Install shared base packages then `pip install numpy pandas pyarrow beautifulsoup4 trafilatura rank-bm25 sentence-transformers regex scikit-learn ir-measures`; use model-specific dependencies as required. Do not load all embedding models simultaneously. Begin with exact cosine search over normalized vectors (float32), later benchmark approximate index recall. A 10k-passage index of 384-dimensional float32 vectors is roughly 15 MB raw; overhead and model memory are separate. Start batch 8/16, max input 256–512 tokens, cache vectors with model revision and corpus hash. BGE-M3 may be heavier; run sequentially on CPU or benchmark small batches.

## 3. Corpus construction and benchmark design

### 3.1 Data sources and reproducible collection

Choose one domain first: public service instructions, university admissions or official technical help. For Nepal public service documents use official sites and publicly available FAQs, manuals and forms; record source institution, URL, fetched time, publication/effective date if known, language, license and status. Do not assume public access permits bulk redistribution. Obtain permission or publish document IDs/URLs, hashes, retrieval scripts and permitted excerpts rather than copyrighted copies. Exclude pages containing personal records, dynamic search results, duplicate notices, nav/boilerplate and pages with no useful content. Respect robots/terms and conservative rate limits; manually curate a small corpus before any scraper. Freeze a dated snapshot so changed pages don't invalidate qrels. Use clear document-level IDs for versions and stable passage IDs.

Optional datasets: [BEIR](https://github.com/beir-cellar/beir) for general retrieval evaluation; choose a small dataset after reviewing its own data license. [FLORES](https://github.com/facebookresearch/flores) for parallel language text or translation diagnostics, not document relevance labels. Check model/dataset language coverage rather than assuming Nepali is supported. Build NepSearch-specific qrels for Romanization and code mixing. Existing retrieval datasets need not represent the exact task; label separately. If corpus is English-only, do not include a Nepali translation of the answer in the index unless explicitly testing a new condition.

### 3.2 Canonical schema and passage preparation

`documents.jsonl`: `{doc_id, source_url, source_title, language, version, fetched_at, effective_date, license, sha256, canonical_text_path}`. `passages.jsonl`: `{passage_id, doc_id, section_path, page, start_offset, end_offset, text, text_hash}`. `intents.jsonl`: `{intent_id, topic, split, information_need, answerable}`. `queries.jsonl`: `{query_id, intent_id, variant, text, author_id, script_profile}`. `qrels.tsv`: `query_id`, `0`, `doc_id`, `relevance`; additionally passage qrels and evidence spans. Use relevance 0 irrelevant, 1 partial, 2 directly useful; unjudged is distinct from 0. Use a fixed corpus per benchmark version and document aggregation rule, e.g. max passage score per document plus deduplication. Passage ranking reported separately. Include answerability labels for absent information, not zero metrics forced into positive retrieval tasks.

Parse headings and paragraphs; remove navigation without deleting substantive content; preserve PDF page indices and source offsets; segment by model tokenizer with target 200–350 tokens and 40-token overlap, keep headings. Freeze chunking across model comparison where possible; document per-model truncation. Deduplicate normalized text exact hash; near duplicate using MinHash/TF-IDF and manual review. Preserve meaningful versions/dates. For primary test retain document versions that are valid as of snapshot; include version-conflict stress test separately. Hash data and audit random 5% for lost content/offsets.

### 3.3 Query writing, judging and splits

Recruit fluent bilingual writers or create draft variants and have humans rewrite/validate naturally. Define scripts precisely: English, Devanagari Nepali, Romanized Nepali (Latin script Nepali grammar, allow loanwords), code-mixed with deliberate mixing and annotate script proportions. Romanized examples can have multiple spellings; include 1–2 natural alternate variants on a subset. Avoid literal translation artifacts. For each information need create one canonical intent then four variants; all variants share qrels only after equivalence validation. Keep one variant per group per condition for balanced paired statistics. Add short/long, spelling noise, acronyms, proper names, numerals, rare terms and ambiguous queries, with annotations. Don't generate all test data with one LLM or treat synthetic errors as natural distribution. Human judges blind to model and variant.

Start with 60 intents (240 variants). Grow to 250 intents (1,000 queries) across 8–12 topics and multiple writers. Use pooling: union top 10–20 results from BM25, character n-gram, dense models, transliteration and manual search; remove model identities, randomize, judge each candidate. Review relevant document coverage and adjudicate disagreements. Report incomplete judgments and optionally bpref/sensitivity analysis. For broad questions multiple documents can be relevant; no single arbitrary positive. Have two judges overlap on 15–25%, measure agreement, resolve using written guidelines. Split 60/20/20 by intent and near-duplicate topic/template groups; if training or tuning retrieval, avoid judged query leakage. Corpus can be shared in a fixed-corpus IR test; separate held-out-document/domain experiment explicitly. Keep test qrels out of runtime indices. Freeze dev/test manifests before selecting weights. Include corpus and annotation data cards.

## 4. Normalization and lexical baselines

`normalize.py` applies Unicode NFC, lowercases Latin text where appropriate, standardizes whitespace and optionally maps Nepali digits to ASCII while preserving original. Never strip all Devanagari combining signs. Detect script ratios with Unicode categories and `regex` script properties, not a forced language label. Segment into Unicode-aware tokens preserving acronyms, product names, digits and hyphens. Compare raw and normalized variants. Romanized Nepali has no universally reliable spelling; use a curated, versioned lexicon from training data only (e.g. common function words and domain terms), preserve multiple candidates rather than overwrite. If adding transliteration or translation, keep original query in parallel; record transformation and candidate count, cap expansion to prevent query drift. For English corpus, Devanagari-to-Latin transliteration alone does not translate Nepali semantics; use domain bilingual lexical mapping or an explicit translation baseline. Optional local translation model only after evaluating coverage and hardware; manual reference translations are oracle, not deployable method.

Build BM25 over tokenized passages and character n-gram TF-IDF (3–5 chars) as a spelling robustness baseline. Fit TF-IDF on corpus only. BM25 baseline may struggle cross-language; report this honestly. Define equal retrieval budget, e.g. each retriever top 50 and final top 10, and control expansion cost. If exact corpus contains no query terms, avoid arbitrary top result: mark no lexical match. Deterministic tie-breaking by passage ID. Exclude unavailable/unauthorized documents from candidate set before search. Save scores/ranks to a run manifest.

## 5. Dense retrieval, fusion and reranking

Start models in order:

| Model | Experiment |
|---|---|
| `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | compact multilingual comparison, document/query encoded as specified |
| `intfloat/multilingual-e5-small` | 384-dimensional E5 model, query/passages prefixes |
| `BAAI/bge-m3` | heavier multilingual model; dense-only first, optional native sparse/multi-vector as separate ablation |

Verify exact model IDs, licenses, revision and max tokens at download. [E5 model card](https://huggingface.co/intfloat/multilingual-e5-small) and [BGE-M3](https://huggingface.co/BAAI/bge-m3) give expected input conventions; claimed language coverage is not evidence of good Romanized Nepali retrieval. Example E5 baseline:

```python
import numpy as np
from sentence_transformers import SentenceTransformer
m = SentenceTransformer('intfloat/multilingual-e5-small', device='cpu')
m.max_seq_length = 512
X = m.encode(['passage: '+p for p in passages], batch_size=8, normalize_embeddings=True)
q = m.encode(['query: '+query], normalize_embeddings=True)[0]
scores = np.asarray(X) @ q
# Apply eligible-document mask before ranking and deterministic tie-break.
ranked = np.argsort(-scores, kind='stable')[:50]
```

`passages` and `query` supplied by validated corpus/query modules. Cache arrays using model/corpus/tokenizer/chunk config hash. Do not mix vector dimensions or stale versions. Build Qdrant collection or FAISS only if needed; evaluate exact-vs-ANN recall. Implement weighted RRF (`sum weight/(60+rank)`), tune on dev using fixed grid (BM25 weight 0.25/0.5/0.75; dense complement). Query expansion is another retrieval list; normalize weights and measure extra cost. Fuse passage IDs first, then collapse to documents with a fixed rule. Optional multilingual cross-encoder on top 10–20 candidates; choose a model with documented multilingual support, evaluate on Nepali slices, cap text length. No guarantee English rerankers generalize.

Optional fine-tuning phase: train only after baseline is frozen. Use train intents, positive passages and manually verified hard negatives; don't treat all unjudged as negatives. Contrastive MultipleNegativesRankingLoss can create false negatives for shared topics; group batches to prevent shared relevant documents. Small batch/gradient accumulation on GPU, early stop on dev nDCG. Compare same frozen test against zero-shot. Avoid overclaiming because dataset small; publish training script and model card only if licensing permits.

## 6. Search service, UI and optional RAG

Implement `retrieval/base.py` interface `search(query, filters, k, config) -> list[SearchHit]` with raw scores, rank, retriever and provenance. `search_service.py` normalizes, selects experiment config, calls baseline retrievers, fuses, deduplicates and returns snippets; highlight literal query terms safely, not fabricated text. Search does not imply answerability. If no eligible results or confidence heuristic below a dev-tuned threshold, display "no strong match found" and suggest reformulation; no invented links. For optional RAG, pass only top evidence spans to local LLM with query language preference and source IDs, require citation per factual claim, validate source IDs and human-assess semantic support. Show original text and version date. Evaluate answer generation separately from retrieval, compare direct passage display.

Storage: `corpus_versions`, `documents`, `passages`, `index_runs`, `queries` (opt-in sanitized logging), `search_runs`, `relevance_labels`, `experiment_runs`. Use versioned indices and atomic switch; preserve old experiment artifacts. Endpoints: POST `/api/v1/search` (query, filters, k, config ID), GET `/documents/{id}` (permitted metadata/snippet), GET `/configs` (approved model configs), POST `/feedback` (relevance correction), POST `/experiments` (local admin job), GET `/experiments/{id}` (metrics and predictions). Never accept arbitrary model IDs/download URLs from UI. UI pages search, comparison side-by-side language variants, corpus explorer, benchmark dashboard, annotation queue. Display source authority/date, retrieved language, actual snippet, rank and model; no unsupported claims. Test Unicode in both browser and database. Repository extras `corpus/`, `normalization/`, `retrieval/{bm25,dense,fusion,rerank}.py`, `judging/`, `evaluation/`. CLI: `nepsearch ingest`, `build-index`, `search`, `export-pool`, `evaluate`, `serve`.

## 7. Evaluation and research methodology

Primary question: how much does ranking quality change across four semantically equivalent language variants when searching the same English corpus? Secondary: do normalization, hybrid fusion or reranking reduce degradation without unacceptable latency? Compare BM25, char n-gram, MiniLM, E5, BGE-M3, hybrid RRF, normalization ablation, expansion/translation ablation and rerank. Keep corpus, qrels, document aggregation, candidate budgets and test queries fixed. Report Recall@5/10 (relevant set denominator), MRR@10 (first relevant), nDCG@10 (graded), zero-hit rate, query latency and resource usage. For unanswerable queries measure false confidence and abstention separately. Use group bootstrap over intent IDs for confidence intervals; paired differences across variants and systems, correct multiple testing or predefine primary comparisons. Report per-language scores, absolute and relative degradation from English (undefined relative if baseline zero), per-topic, length, mixed-script and spelling-noise strata. Use test once after freezing choices. For incomplete qrels, label judgment coverage and pool bias. Human review 30–50 failure groups, categorize translation mismatch, lexical gap, rare terms, token truncation, topic confusion, irrelevant rerank and corpus incompleteness.

Acceptance: all four variants correctly linked to intent; no near-duplicate leakage across splits; manual validation of equivalence and source provenance; index built reproducibly; no forbidden corpus docs in results; benchmark rerunnable with exact revision. Aim for measurable improvement over BM25 on Romanized/code-mixed dev data; no pre-assumed result. Research paper candidate: *Evaluating the Robustness of Multilingual Sentence Embeddings for Romanized and Code-Mixed Nepali–English Information Retrieval*. Conduct literature review of multilingual IR, transliteration, code-mixed retrieval and benchmarks before novelty claim. Publish dataset card with licenses, annotator guidelines, demographics only in aggregate with consent, biases and limitations.

## 8. Roadmap and test checklist

| Week | Implementation | Acceptance |
|---|---|---|
| 1 | Domain and source policy, 100 docs, 20 intents | Validated UTF-8/offsets and equivalent queries |
| 2 | Parser, document deduplication, passage index, annotation format | Deterministic hashes and sample qrels |
| 3 | BM25 and char baseline, E5 exact cosine | Same query reproducible rankings; CPU runs |
| 4–5 | Expand intents/corpus, pool judging, freeze splits | Human reviewed qrels, disagreement tracked |
| 6 | MiniLM/BGE experiments, normalization/fusion | Dev grid results, no test tuning |
| 7 | Rerank/expansion, latency profiling | Documented cost-quality trade-off |
| 8 | API, UI, comparison dashboard | Four scripts displayed, links and snippets work |
| 9–10 | Frozen test, statistics, error analysis, dataset release | Reproducible tables, data/model cards and paper draft |

Tests: Unicode composed/decomposed marks, Nepali digits, Romanized typos, empty query, repeated words, mixed-script token boundaries, stable ties, duplicate passages, stale index mismatch, no unauthorized results, model offline, unknown filter, unanswerable intent, qrels parsing, nDCG known toy example, paired group bootstrap. Demo: search same intent in four representations, show ranked results and compare models, inspect evidence/source, show held-out language gap chart and documented limitations. References: [E5](https://huggingface.co/intfloat/multilingual-e5-small), [BGE-M3](https://huggingface.co/BAAI/bge-m3), [BEIR](https://github.com/beir-cellar/beir), [FLORES](https://github.com/facebookresearch/flores), [ir-measures](https://ir-measur.es/), [Sentence Transformers](https://sbert.net/). Actual corpus access, annotation resources, hardware and results remain to be verified; code examples are starter specifications.
