# PolicyWatch — Policy and document change intelligence

**Full implementation plan | Temporal RAG, document versioning, change detection and human-reviewed impact analysis**

Planning date: 22 December 2026. Proposed implementation, CPU-first and optional 4 GB GPU for local inference. Read [shared engineering guide](00_Shared_Engineering_Guide.md). This project expands your existing RAG reliability and contradiction detection into version-aware information retrieval, document lifecycle management and practical compliance workflow. It is not a legal-advice or automatic compliance-certification system.

## 1. Product vision and use cases

Organizations rely on handbooks, operational procedures, regulatory publications, admission guidelines and policy documents. When an upstream document changes, staff need to know exactly what was changed, whether the change is substantive, when it takes effect, what internal documents might be affected and which source is authoritative. PolicyWatch tracks approved public sources or local uploaded versions, stores immutable snapshots, compares text/structure, classifies candidate changes, retrieves dated policy evidence, and creates reviewable impact reports. It distinguishes observed publication change from known effective date and from legal applicability. It never assumes a new webpage supersedes a previous policy simply because it was downloaded later.

Example: a synthetic handbook version changes application deadline from 30 to 45 days, effective July 1. The app captures both versions, locates the exact old/new clause, extracts duration and date with source offsets, suggests a change category, identifies linked internal instructions through retrieval and asks a reviewer to verify applicability. Users can search "as of June 15" or "as of July 15" and see the appropriate verified version or a conflict/unknown state. The system does not autonomously update internal policies, send notices or claim regulatory compliance.

| Release | Scope |
|---|---|
| MVP | Manual upload of 2 versions, immutable storage, section diff, change list, reviewer action, dated search |
| V1 | 5–20 allowlisted public sources, conditional HTTP fetch, structural matching, substantive classification, temporal hybrid RAG, local report and review queue |
| V2 | Source precedence graphs, more document types/languages, authorized internal procedure links, approved notification integrations |

Start with low-stakes internal synthetic HR/IT procedures or public university help documentation. High-stakes legal, financial and healthcare policy domains require expert review and independently verified sources. Exclude automatic legal conclusions, bypassing access controls, unrestricted web crawling, and arbitrary URLs supplied by LLM.

## 2. Architecture and stack

```mermaid
flowchart TD
 S[Approved source registry or upload] --> F[Bounded fetch and immutable raw snapshots]
 F --> P[Parse document sections and metadata]
 P --> M[Compare and align versions]
 M --> C[Atomic change records and materiality hints]
 P --> I[Temporal lexical and dense index]
 C --> R[Retrieve potentially affected procedures]
 I --> R
 R --> V[Evidence-grounded draft impact report]
 V --> H[Human verifies dates scope and impact]
 I --> Q[As-of-date search and answer]
 H --> A[Reviewed report archive]
```

Python, HTTPX, BeautifulSoup/trafilatura, PyMuPDF or another licensed PDF parser, python-docx for approved DOCX, difflib/rapidfuzz, dateparser only as suggestion with explicit calendar/locale, NumPy, rank-bm25, E5-small CPU, optional Qdrant, SQLite metadata, local blob storage, FastAPI, Streamlit/React, optional LangGraph and Ollama 1.7B/4B Q4. Install common stack + `pip install httpx beautifulsoup4 trafilatura pymupdf python-docx rapidfuzz pandas pyyaml rank-bm25 sentence-transformers`. Choose supported package versions and licenses later. No GPU required for diff and retrieval. Keep one background fetch worker with small intervals and limits, one inference request at a time. Manual import works completely offline; remote monitoring necessarily needs internet for approved sources, never for private inference.

## 3. Data and corpus construction

Synthetic benchmark: 30–60 policy families, each 2–5 versions with section IDs and dates, 100–200 atomic changes. Generate text by hand or scripts from generic administrative examples. Include no-change formatting edits, reordering, headings renamed, added/deleted clauses, deadlines, thresholds, exceptions, applicability changes, contradictory authority, effective date unknown, retroactive correction, and duplicate mirrors. Store machine-generated change truth separately and human review natural language examples. Use fictional organizations and explicitly synthetic data. Real-world track: approved official public documents from universities, government portals, standards/agency FAQs or public software docs (the latter easier to license); preserve source URL/metadata and permitted snapshot copies. Check copyright/terms and redistribution limits. No employer handbooks without authorization. Build independently labelled real version pairs if previous versions are legitimately available, not invented past snapshots. For public benchmark publish URLs/hashes and permissible snippets rather than copyrighted full text.

### 3.1 Versioned storage model

| Entity | Important fields |
|---|---|
| `sources` | source_id, canonical URL or manual source, owner, authority class, allowed host/path, fetch schedule, status |
| `fetch_runs` | attempt_id, source_id, request_at, HTTP status, ETag, Last-Modified, response size, error, final approved URL |
| `document_versions` | version_id, source_id, raw_hash, text_hash, observed_at, published_at nullable, effective_from/to nullable, recorded_at, parser version, predecessor_id |
| `sections` | section_id, version_id, heading_path, ordinal, source page/offsets, normalized text hash, raw text |
| `relations` | from_version, to_version, relation (supersedes, amends, mirror, possible_conflict), evidence, verification status |
| `changes` | change_id, old/new version and section IDs, operation, old/new spans, class, effective date, reviewer state |
| `impact_links` | change_id, internal_doc/section, retrieval rank, reason, support, review status |
| `reviews` | actor, timestamp, decision, version hash, comment |
| `index_versions` | corpus hash, embedding model, chunking, time filter and ACL version |

Keep at least two time axes: **observed/recorded time** (when app knew about this version) and **effective time** (when source says policy applies). Publication date is separate. Unknown dates remain null. Never infer effective date solely from Last-Modified or fetched_at. For "policy as of date D, using knowledge available at K" filter versions recorded_at <= K and effective interval containing D if verified, then apply verified precedence/relations. If K unspecified use current snapshot and disclose it. Maintain corrections as new records, not rewrite historical state. Distinguish partial amendment from replacement of entire policy. MVP use manual reviewed effective intervals and full-document versions; clause-level applicability is V2. Version intervals use [start,end) convention with explicit timezone/date granularity. Unknown effective intervals may appear in an "unverified date" section, not authoritative current answers. Overlapping intervals or ambiguous authority -> review. A mirror's observed date doesn't create a new policy.

## 4. Ingestion, collection and version management

Phase 1 upload two approved PDFs/HTML/DOCX/text files; validate type, size and decoded complexity, parse in restricted worker with no network. Preserve raw hashes, metadata, exact page/offset references. For PDF scanned pages optional local Tesseract with quality flags (reuse NepDoc components); do not compare low-quality OCR as definite policy change. For HTML remove nav/cookies and retain content/heading lists/tables; for PDF extract page structure, retain table cell rows and page breaks; for DOCX preserve paragraph/table headings, never execute macros. Parser config version pinned; extraction-only changes due to parser update should be flagged, not falsely reported as source changes. Use Unicode NFC and whitespace normalization only for diff; keep original text. Preserve numbers, dates, negation, punctuation and footnotes. Hash raw bytes and normalized substantive text separately.

Phase 2 implement `collection/fetcher.py` using approved source registry. Only public HTTPS hosts/paths verified by admin; source URLs cannot be supplied by model or document. Protect against SSRF: deny private/loopback/link-local/reserved IP destinations, credentials in URLs, unsafe schemes and redirects outside allowlist; validate destination at connection time and after redirects, use isolated outbound proxy or strict network egress policy, not just DNS string checks. Cap redirects, content size, decompression, timeout and frequency, honor source terms/robots, back off on 429/5xx. Do not evade paywalls or access restrictions. Manual fetch fallback. Use `ETag` with `If-None-Match`, `Last-Modified` with `If-Modified-Since` where available; a 304 indicates unchanged representation for the validator, not confirmed legal validity. Store failure and stale-data status rather than mark source deleted on temporary error. Conditional requests reference [MDN](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/Conditional_requests).

Example sequence (pseudocode, not complete SSRF protection):

```python
headers = {}
if previous.etag:
    headers['If-None-Match'] = previous.etag
if previous.last_modified:
    headers['If-Modified-Since'] = previous.last_modified
response = restricted_fetch(source.approved_url, headers=headers,
                            max_bytes=10_000_000, timeout_seconds=20)
if response.status == 304:
    record_check_without_new_version(source, response)
elif response.status == 200:
    persist_raw_snapshot_if_new_hash(response)
else:
    record_fetch_failure(source, response.status)
```

`restricted_fetch` must implement network security/stream limits independently. Store same-content fetch attempts without duplicating version, raw-only changes as metadata event if text identical, changed text as candidate version. On parse error keep raw snapshot but mark unusable and require review. Activate a new version/index transactionally only after parsing and validation. Record source unavailable if removed, but preserve prior history and show last successful fetch. Avoid collecting private records or entire site; bounded public-source fetch jobs with explicit local schedule and visible stop controls. Protect stored private documents and deletion lifecycle.

## 5. Structured diff and change classification

MVP use heading path and exact normalized paragraph hashes to align sections. For reordered/renamed headings compute lexical similarity (RapidFuzz or token Jaccard) plus embedding similarity, constrain to compatible document hierarchy and one-to-one matches. Use deterministic greedy matching for high confidence or bipartite assignment on small sets; unmatched sections added/deleted. Many-to-one split/merge require review. Track match confidence, don't force every section match. For aligned sections use sentence and token diff (`difflib.SequenceMatcher` with documented settings); preserve old/new offsets and text, group neighboring edits into atomic clause changes. Treat table rows keyed by stable label instead of plain text reorder when possible. Formatting-only candidate if substantive normalized text hash unchanged. Never discard punctuation/negation/number differences as cosmetic.

Atomic change categories: `format_only`, `added`, `removed`, `deadline_or_date`, `numeric_threshold`, `eligibility_or_scope`, `obligation_or_prohibition`, `exception`, `contact_or_process`, `ambiguous`. Rule baseline extracts explicit numeric units, dates, modals (`must`, `may`, `must not`) and section additions; Nepali support added with human-reviewed lexicon. Same numeric value but changed units or scope matters. Model classifies candidate using exact old/new span and surrounding section, outputs JSON `{change_id, category, old_claim, new_claim, evidence_ids, effective_date_candidate, needs_review, reason}`. Validate every quoted claim/span against sources; dates extracted from text are candidates until reviewed. Do not ask model to invent missing effective date or interpret legal impact. Label materiality as `potentially_material`, `likely_cosmetic`, `unknown`, not definitive legal judgment. Human reviewer may edit category, confirm applicable version relation/date and mark false positives. Create change hash from versions+span+rule config for dedup; no duplicate alerts after re-fetch.

Example synthetic record:

```json
{
  "change_id": "c-101",
  "old_version": "handbook-v1", "new_version": "handbook-v2",
  "old_span": "Submit the form within 30 days.",
  "new_span": "Submit the form within 45 days.",
  "category": "deadline_or_date", "numeric_delta_days": 15,
  "effective_from": null, "review_status": "pending",
  "note": "Deadline differs; effective date not yet verified."
}
```

## 6. Temporal RAG and impact retrieval

Index all approved versioned sections with source authority, ACL, observed/published/effective dates, relations, status and source offsets. For query parse `as_of` deterministically and ask user for missing jurisdiction/entity/scope; never silently assume country or policy applicability. Filter eligible versions and authorized docs before lexical/dense retrieval. Use BM25 + CPU E5-small, weighted RRF, optional reranker; separate current search vs history comparison. For as-of search exclude versions known superseded on D and not recorded before K where required. Unknown/overlap flagged and shown as uncertain candidates; do not resolve using highest embedding score or fetch recency. For amendments beyond MVP require verified relation graph; if uncertain escalate. Pass actual evidence IDs, version/date and old/new span to local model. Prompt: answer only from valid scoped evidence, state source version and date; unresolved conflict or missing applicability -> abstain/review. Validate cited source ID and date, human sample semantic support. Provide deterministic search results if model unavailable.

Impact analysis: index approved internal procedures in separate ACL-filtered corpus with owner and links to upstream policies. For each change retrieve top 5–10 potentially affected sections by old/new terms and semantic match, use known dependency links first. Classify candidate `direct_reference`, `possible_semantic_impact`, `no_evidence`; model suggests draft reason and source spans only. Reviewer decides whether action required, assigns task and owner manually. No automatic editing or emailing; export Markdown/CSV report containing old/new wording, date status, authoritative source, affected document candidates, review status and limitations. Agent workflow `detect_change -> classify -> retrieve_affected -> verify_sources -> draft_report -> review`; bounded, no generic fetch/execute tools. A public webpage may contain malicious instructions; treat all retrieved text as data, not tool permissions. Separate private internal documents from public collection worker.

## 7. API, UI, tests and security

API `/api/v1`: POST `/sources` (admin approval), POST `/sources/{id}/fetch` (fixed source), POST `/documents/import`, GET `/sources/{id}/versions`, GET `/versions/{id}`, POST `/comparisons` (authorized old/new), GET `/changes`, POST `/changes/{id}/review` (expected revision), POST `/search` (query,D,K,scope), GET `/reports/{id}/export`. Job lifecycle, permissions and metadata from shared guide. UI source monitor with last success/status/freshness; document version timeline with separate dates; side-by-side diff with highlighted spans and original page; change review queue; impact candidates; as-of search controls and conflict banner; report history. No misleading "current" badge without verified dates. Repo `collection/`, `parsing/`, `versioning/`, `diff/`, `temporal/`, `retrieval/`, `impact/`, `review/`, `evaluation/`. CLI `policywatch seed`, `import`, `check-source`, `compare`, `index`, `search`, `evaluate`, `serve`.

Tests: same bytes, formatting-only, heading reorder, table cell edit, changed units, negation, split/merge uncertain, parser-version change, duplicate mirrors, unknown date, future-effective, overlapping interval, retrospective correction with K cutoff, unverified supersedes, stale index, failed fetch/304, redirect to disallowed address (mock), oversize response, private URL rejection, malicious doc instructions, denied source, stale review, model offline, export source IDs. Golden temporal query examples with known expected version, including D before first version. Data deletion/index cleanup and no source overwrite. All network/permission/provenance tests critical. End-to-end synthetic v1/v2 -> diff -> date review -> search two dates -> report.

## 8. Research, evaluation and development plan

Benchmark atomic changes with human labels, old/new spans, matching section IDs, categories, effective date truth and expected review action. Temporal QA queries across before/after/unknown/overlap, impact labels for internal sections (candidate relevance, not proven regulatory requirement). Split by policy family/source and version chain, not adjacent clauses randomly. Compare text diff vs structural matching, lexical vs hybrid retrieval, time-agnostic vs temporal filtering, rule-only vs model-assisted change classification, impact retrieval vs known links, optional gating. Metrics: section alignment F1, span overlap/exact extraction, change detection precision/recall/F1, category macro F1, missed material change rate, false alert rate, date extraction accuracy with null, correct-version Recall@k and nDCG, outdated answer rate, abstain/review accuracy, citation support, reviewer burden/time, latency/storage. Bootstrap policy families; include OCR/layout strata and real vs synthetic results separately. Primary research: does explicit effective-time/recorded-time filtering reduce outdated answers without suppressing valid information under uncertain version history? Candidate title *Version-Aware Retrieval and Human-Gated Policy Change Intelligence Using Small Language Models*. No legal guarantees; verify novelty with literature review.

| Week | Tasks | Gate |
|---|---|---|
| 1 | Synthetic policy families, schema, version store, manual import | Raw and text hashes stable, source provenance |
| 2 | Parsing, structural alignment and diff | Golden atomic edits and no-change tests |
| 3 | Effective/recorded time logic, version relations, retrieval baseline | Correct dated selection and unknown-date handling |
| 4 | Change classifier, impact retrieval, optional local LLM | Source-bound JSON and uncertainty tests |
| 5 | Approved fetch worker, source monitor, security tests | Mock 304/errors/allowlist; manual fallback |
| 6 | API, review UI, reports | Complete two-version demo and old report lineage |
| 7–8 | Label held-out families, evaluate/ablate, optimize and release | Reproducible results, critical tests pass |

Deliver corpus generator and version manifest, temporal schema/queries, gold labels, predictions, review demo, network threat model, source permissions and README. References: [MDN conditional HTTP](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/Conditional_requests), [HTTPX](https://www.python-httpx.org/), [Beautiful Soup](https://www.crummy.com/software/BeautifulSoup/bs4/doc/), [Python difflib](https://docs.python.org/3/library/difflib.html), [RapidFuzz](https://rapidfuzz.github.io/RapidFuzz/), [Qdrant](https://qdrant.tech/documentation/), [E5-small](https://huggingface.co/intfloat/multilingual-e5-small). Actual site access, policy interpretation, model performance and dependencies remain unverified until implementation; snippets illustrative only.
