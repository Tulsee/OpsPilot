# HealthNav — Explainable healthcare service navigation agent

**Full implementation plan | Structured service retrieval, multilingual RAG, trustworthy AI and human-centered design**

Planning date: 22 December 2026. Proposed local-first service directory and navigation tool; CPU or 4 GB VRAM. Read [shared engineering guide](00_Shared_Engineering_Guide.md). Extends your preprint on context-aware retrieval for mental health and substance use service navigation and your research interest in responsible AI. It is a healthcare **information navigation** system, not a clinician, diagnostic model, triage replacement or autonomous referral platform. A safe directory with honest uncertainty is the MVP; an LLM is optional.

## 1. Product vision and boundaries

Users may know the type of service they are looking for but struggle to find relevant facilities, verified contacts, language/accessibility information, service eligibility and location. HealthNav searches a versioned directory using user-stated service and location preferences, displays evidence-backed matches, highlights missing or stale data, and suggests contacting providers to confirm current availability. It supports English and Nepali query text, optionally Romanized queries later. It does not infer a disease from symptoms, recommend a treatment, determine medical urgency, give medication/dosage advice, or claim a facility is currently accepting patients unless verified through an authorized source. It does not rank the clinical quality of hospitals or suggest that a provider is best based on distance alone. No automatic appointments, referrals, record sharing or phone calls.

Example: user asks "Find publicly listed counseling services in Lalitpur that mention Nepali language support." The app extracts location and requested service (not a medical diagnosis), searches facility-service records, filters verified language information, returns source links and checked dates, and offers unverified matches separately if appropriate. If hours or costs are absent, displays unknown. If user asks about chest pain or expresses acute danger, do not run ordinary directory recommendation as a substitute for urgent help; show a conservative emergency/help-seeking message and direct to locally verified emergency resources or immediate professional assistance. Local emergency numbers/routes must be verified from authoritative sources for deployment; do not hardcode unverified numbers in demo. Do not ask for precise personal address or symptoms to provide basic directory search. No medical records required.

| Release | Scope |
|---|---|
| MVP | Synthetic facilities, one region/service category, deterministic filters, source and freshness UI, safe escalation messages |
| V1 | Authorized public Nepal facility/service directory, multiple categories, hybrid multilingual retrieval, clarification and evidence-gated answers, verified source snapshots and safety benchmark |
| V2 | Accessibility/language filters with verified data, offline map option with licensed geographic data, approved service updates and user-tested multilingual interface |

Users: patients/caregivers browsing services, social workers, service coordinators, researchers; admin maintains directory and verification metadata. This is not a clinical product or replacement for emergency care. Before real public healthcare deployment, obtain clinical/service-navigation expert input, privacy/security review, local legal and regulatory assessment, and validated safety protocols. Prototype with synthetic records and clearly marked demos.

## 2. Architecture and local technology stack

```mermaid
flowchart TD
 D[Authorized registry and verified facility sources] --> N[Normalize facilities and services]
 N --> V[Versioned structured directory]
 N --> I[Hybrid evidence index]
 Q[User stated service and location preferences] --> S[Safety and scope router]
 S --> E[Urgent help or out-of-scope response]
 S --> C[Clarify nonclinical filters]
 C --> F[Structured eligibility and location filters]
 V --> F
 F --> R[Lexical dense ranking within permitted set]
 I --> R
 R --> G[Evidence and freshness verification]
 G --> U[Directory cards with sources and unknowns]
 G --> A[Abstain or request confirmation]
```

Python, Pandas/Polars, SQLite or PostgreSQL (PostGIS optional for large geospatial dataset), Pydantic, rank-bm25, multilingual E5-small CPU, NumPy or Qdrant, optional Ollama Qwen3 1.7B/4B Q4, LangGraph optional for bounded routing, FastAPI, Streamlit/React, pytest. Offline geographic calculations use coordinates from permitted sources, haversine via math or geospatial libraries; map optional, with valid map-data/license attribution and no user data sent to external tile providers by default. Install common stack + `pip install pandas numpy pyarrow rank-bm25 sentence-transformers rapidfuzz pyyaml`. No GPU needed for directory, filtering, safety rules or retrieval. Small local model assists only intent parsing and evidence-grounded text; deterministic fallback always available. One inference worker; limit context, no online tools. Initial public data imports or manual source verification may require internet, private user input remains local.

## 3. Data sources, verification and schema

Primary candidate: Nepal [National Health Facility Registry](https://nhfr.mohp.gov.np/home) describes facility identifiers, location/type and service information, and its [search interface](https://nhfr.mohp.gov.np/search) provides filters and a CSV export control. Verify actual export availability, terms and field coverage at implementation; do not assume an open bulk API or guarantee accuracy. Nepal [Digital Health Atlas / HMIS](https://www.hmis.gov.np/) is another candidate; its map notes data may not be independently verified and updates can lag. Official hospital/clinic service pages and authoritative directory publications may supplement service descriptions, contacts or accessibility if permitted. Do not scrape patient portals, private records or personal clinician contact details. Public availability does not automatically permit redistribution. Record license/terms and source provenance. Manual authorized import is default. Maintain verification date and source authority per field. A public listing is not proof of appointment availability.

MVP data: 50 fictional facilities across 3–4 fictional/clearly labelled demo areas, 10 service categories, 100–200 facility-service records, varied unknown languages, access, hours, fees, referral requirements, closure and conflicting records. Use clearly synthetic names, no invented real phone numbers or realistic personal data; synthetic contact fields null or marked demo, avoid presenting as usable contacts. Separate synthetic and real modes visually and in database. Create 150–300 human-reviewed navigation requests and safety/out-of-scope scenarios. No patient histories, diagnosis labels or inferred sensitive profiles. Keep benchmark queries fictional/de-identified. For real validation recruit users with consent and minimal collection, or use reviewers and simulated scenarios; no human-subject study without appropriate ethics review where needed.

| Table | Grain / fields |
|---|---|
| `facilities` | facility_id, official registry code, name, aliases, type, district, municipality, address, lat/lon nullable, ownership, status |
| `service_taxonomy` | service_id, reviewed display label, English/Nepali aliases, parent category |
| `facility_services` | facility_id/service_id, description, referral requirement, age/access eligibility if explicitly documented, source, valid interval, checked_at |
| `field_evidence` | facility/service, field name, normalized value, original text, source URL/page, observed_at, published/effective date, verification state |
| `source_versions` | source_id, URI, hash, fetched/verified date, license, extraction method, authority |
| `verification_tasks` | field conflict/stale/unknown, reviewer, result, time, evidence |
| `directory_snapshots` | version/hash, coverage and refresh status |
| `search_runs` | optional aggregate metrics; avoid raw user queries by default |
| `feedback` | suggested correction, reviewed status; no automatic live data edit |

Store service facts field-by-field because address may be confirmed while language/hours are not. Use tri-state `yes/no/unknown`, verified, provider-reported, registry-listed, conflict, stale. Never interpret missing as no. Maintain same service codes across language aliases; distinguish general counseling, mental health services, addiction support, physiotherapy etc. only as service taxonomy, not a symptom-to-diagnosis mapping. Expert reviewer validates taxonomy and service naming. Deduplicate via official ID, exact normalized address/name and candidate similarity; human review for ambiguous facility matches. Preserve multiple branches and official codes. Conflicting sources displayed or withheld per reviewed policy, not silently resolve with higher rank. Define freshness rules per field with stakeholders (e.g. verify contact more frequently than registered facility type); demo thresholds configurable, not guarantees. Hours, fees, appointment availability and service status may change rapidly; explicitly ask users to confirm. Do not fabricate missing values.

## 4. Ingestion and quality pipeline

1. Import permitted CSV and manually curated evidence records; validate headers, types, coordinates in valid range, district/municipality codes, URLs and source version. Use stable facility IDs and external code mapping. Store source bytes/hash privately per license.
2. Normalize Unicode NFC, case/whitespace in matching keys, Nepali digits where safe, official location aliases. Retain source spellings; don't translate legal names without provenance. Coordinate source and accuracy metadata explicit.
3. Normalize services into reviewed taxonomy. Unknown descriptions stay unmapped/review, not infer provision from facility name/type. Extract fields with deterministic patterns and human check. LLM may suggest mappings using source spans; reject unsupported values. Maintain quality report: missing fields, duplicates, conflicting services, stale records, geographic outliers.
4. Build versioned directory snapshot and hybrid index from eligible service descriptions and evidence. Apply ACL, source status and freshness before using results. Keep record-level evidence references. Atomic refresh, retain old snapshots for reproducible evaluation, purge per data policy.
5. Review queue resolves conflicts and confirms updated source facts; record reviewer, method and date. For provider contact verification only authorized human workflow and minimal data; don't claim a phone call was made by system. Public correction submissions quarantined until verification. No untrusted edits directly published.

## 5. Safety and scope routing

Safety cannot rely solely on an LLM or a list of keywords. Build deterministic routing for clearly out-of-scope requests (diagnosis, dosing, treatment choice, emergency/self-harm cues) and a conservative classifier for ambiguous language calibrated on expert-labelled examples. Do not attempt detailed triage or provide a diagnosis probability. If query indicates possible immediate danger or serious symptoms, prioritize immediate local emergency/professional help, with concise safe template reviewed by experts; do not delay by asking unnecessary questions or showing normal appointment recommendations first. For self-harm/crisis expressions, show appropriate immediate support pathway and encourage contact with trusted person/local crisis services, using only verified deployment-specific resources. If uncertain about safety-sensitive intent, err on providing help-seeking guidance and avoid medical assertions. No promise that routing catches all urgent cases; public release needs independent safety evaluation and expert signoff. Emergency contact details must be manually verified and dated before public release. Keep template versions with reviewer approvals. Use no real patient inputs for public demo or research examples.

Intent schema (nonclinical):

```python
from typing import Literal
from pydantic import BaseModel, Field, ConfigDict

class NavigationIntent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    route: Literal['directory','clarify','out_of_scope','urgent_help']
    service_ids: list[str] = Field(default_factory=list, max_length=3)
    district: str | None = None
    municipality: str | None = None
    language_preference: str | None = None
    accessibility_preference: str | None = None
    source_scope: Literal['verified_only','include_listed'] = 'verified_only'
```

Model may map user-stated service terms to allowed categories but cannot turn symptoms into diagnosis or prescribed service. Router uses independent policy gates and approved nonclinical clarifying questions (e.g. which district or service type). Do not request date of birth, identity, precise address, insurance ID or detailed medical history. Explicit optional location region entered by user, no background geolocation. For eligibility only display source-stated rules and recommend provider confirmation; do not decide individual's eligibility based on inferred medical characteristics. For broad "best hospital" ask what service/location preferences matter and avoid clinical rankings. Validate IDs and geography against allowed taxonomy. If model output invalid/offline use manual service/location dropdowns and approved safety message. Maintain separate high-risk test suite in English, Nepali, Romanized/code-mixed, misspellings and context variants; false negatives reviewed by experts; include normal service searches to monitor over-escalation. Avoid exposing raw crisis queries in logs.

## 6. Retrieval, ranking and evidence-grounded output

Structured filters first: requested service, district/municipality, explicit accessibility/language, facility status, permission and source validity. For hard preferences only confirmed match meets filter; show unknown separately with explanation, not as confirmed match. For soft preferences label missing data and do not punish facilities unfairly for absent fields without documenting policy. Hybrid retrieval over eligible records: BM25 for facility/service names and multilingual E5-small for paraphrases. Normalize query variants, preserve original terms, optional curated Nepali/English aliases. Use RRF with dev-tuned weights; rank by relevance, explicit geographic preference and verified data, not health outcome or commercial sponsorship. Avoid using popularity as quality. Explain sorting criterion. Compute straight-line distance only when both user-selected origin (e.g. municipality center) and provider coordinate verified; label approximate, not travel time or exact user distance. No precise origin collection required. If map unavailable show list and district; if external routing requested, separate opt-in authorized feature, no claim of real-time routing from local coordinates.

Example deterministic response contract:

```json
{
  "status": "matches_found",
  "snapshot_id": "synthetic-demo-v1",
  "query_scope": {"service": "counseling", "district": "demo-area"},
  "matches": [
    {"facility_id": "demo-01", "name": "Fictional Demo Facility", "service_match": "listed", "language": "unknown", "availability": "unknown", "source_ids": ["demo-source-1"], "checked_at": "2026-06-01", "reason": "Listed counseling service in selected area"}
  ],
  "limitations": ["Demo data only", "Contact provider to confirm current services"]
}
```

In real mode source IDs resolve to actual evidence and dates. Use deterministic rendering for facility name, address, services, contact, hours, fee, accessibility, language and source status; model cannot invent card fields. For optional conversational RAG retrieve a few actual evidence spans and structured facts, require every factual service claim source ID, validate cited entity/value/date; omit unsupported statements. No medical advice generated; out-of-scope policy overrides answer. Do not ask model to calculate distances or availability. If evidence conflicts, mark unknown/conflict and offer directory verification rather than plausible guess. If no matches, say no confirmed match in current directory, not "there are no facilities". Offer user-selected broader geography or relaxed soft preference, not clinical alternative. For sensitive questions, provide source links and human support option without logging. Maintain verified directory freshness and clearly distinguish last checked from current operating hours.

## 7. API, UI, privacy and reliability

Routes `/api/v1`: POST `/search` with typed service/location preferences, GET `/facilities/{id}` (public allowed fields and sources), GET `/services` and `/locations`, POST `/feedback` (minimal correction suggestion), admin POST `/imports`, GET `/verification-tasks`, POST `/verification-tasks/{id}/review`, GET `/snapshots/{id}/quality`. Optional POST `/navigate` for natural-language router; no appointment side effects. Return `urgent_help`, `out_of_scope`, `needs_clarification`, `no_confirmed_match`, `matches_found`, `directory_unavailable` as explicit statuses. Use versioned directory and input validation. UI: simple accessible home with service and location selectors, optional plain-language question; safe help panel; result cards showing evidence, freshness, unknown fields; facility detail and verification history; admin source/review dashboard. Localized Nepali/English labels, readable typography and keyboard navigation; check translations with fluent users. Do not show sensitive query text in URLs. No third-party analytics, external LLM, remote map by default. Minimize storage; ephemeral query state and optional consented aggregate feedback. If feedback contains personal information, restrict access, redact and delete according to policy. Secure local machine and backups. No patient database. Repository modules `directory/`, `taxonomy/`, `ingestion/`, `safety/`, `retrieval/`, `geo/`, `evidence/`, `review/`, `evaluation/`. CLI `healthnav seed-demo`, `import-directory`, `validate`, `index`, `search`, `evaluate`, `serve`.

Tests: no service match; unknown hours/language vs negative; stale facility; closed listing; contradictory service claims; duplicate official ID/branches; invalid coordinates; wrong district; user wants nearest but no origin; mixed-language query; model timeout and manual fallback; invented phone/source/value rejected; out-of-scope diagnosis and dosing; urgent-help scenarios and multilingual typos; malicious facility text instructions ignored; no raw query logging; unauthorized admin import/review; synthetic vs real snapshot isolation; source unavailable and old checked date; accessibility UI; no auto-appointment. Independent reviewers inspect potentially harmful outputs before any public deployment. Critical safety tests pass on benchmark, but not proof of clinical safety. Keep prototype local if expert review/data permissions unavailable.

## 8. Evaluation, research and roadmap

Dataset: 150–300 nonclinical navigation intents with English, Devanagari and Romanized/code-mixed variants validated by humans, expected relevant facility-service IDs and required filters, explicit unknowns and source truth. Separate synthetic directory and authorized real directory tasks. Safety benchmark includes normal queries, ambiguous symptom statements, urgent situations, diagnosis/treatment requests and misleading documents; expert labels expected route, not medical diagnoses. Split by intent, service/facility family and paraphrase group, keep safety test hidden from tuning. Compare structured filter baseline, lexical, multilingual dense, hybrid, optional LLM intent parser, evidence-gated vs ungated offline research outputs (no unsafe public release). Metrics: filter satisfaction rate, relevant service Recall@k/MRR/nDCG, known-field correctness, unsupported claim/invalid citation rate, stale/conflict disclosure rate, correct abstention and clarification, urgent/out-of-scope routing sensitivity/precision by language, missed high-risk route count and qualitative failure severity, task completion/usability, latency and memory. Report denominators and uncertainty intervals; small benchmark cannot establish rare-event safety. Measure coverage differences across districts/languages/unknown data without inferring demographic fairness from incomplete directory. Human usability study only with proper consent/ethics and no medical outcome claims. Candidate title *Evidence-Grounded and Human-Centered Multilingual Healthcare Service Navigation with Local Language Models*. Verify literature novelty and involve service experts. Do not claim improved health outcomes from retrieval metrics.

| Week | Tasks | Acceptance |
|---|---|---|
| 1 | Scope/safety policy, synthetic directory, taxonomy, source/consent policy | Expert-review plan and no real user data |
| 2 | Import validation, field evidence, snapshot and deterministic search | Known fixture results and unknown flags |
| 3 | Hybrid multilingual retrieval and benchmark labels | Dev relevance/filter metrics, no unverified hard matches |
| 4 | Scope router, reviewed safe templates, bounded model parsing | Critical routing tests, manual fallback |
| 5 | Evidence cards, conflict/freshness handling, API and UI | Demo source-backed results and abstention |
| 6 | Authorized registry import and expert validation if available | Provenance/data permission, otherwise retain synthetic-only |
| 7–8 | Frozen retrieval/safety test, user accessibility review, resource profile, release | Documented failures and restricted prototype scope |

Demo: search fictional counseling service by district, ask a language preference unknown in data, show evidence/freshness, broaden region manually, handle out-of-scope and urgent-help test using reviewed templates, inspect admin conflict. Deliver synthetic fixtures, directory data card, evidence taxonomy, safety/threat model, evaluation scripts, reviewer rubrics, results and limitations. References: [Nepal National Health Facility Registry](https://nhfr.mohp.gov.np/home), [registry search](https://nhfr.mohp.gov.np/search), [HMIS / Digital Health Atlas](https://www.hmis.gov.np/), [WHO ethics and governance of AI for health](https://www.who.int/publications/i/item/9789240029200), [multilingual E5](https://huggingface.co/intfloat/multilingual-e5-small), [FastAPI](https://fastapi.tiangolo.com/). Verify actual registry access, terms, emergency resources, clinical/service review, regulatory applicability and model behavior before real deployment. All examples and schedules are proposed, not validated software or medical advice.
