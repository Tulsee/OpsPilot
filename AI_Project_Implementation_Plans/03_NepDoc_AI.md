# NepDoc AI — Local Nepali document intelligence

**Full implementation plan | OCR, document layout, computer vision, NLP and human review**

Planning date: 22 December 2026. Proposed software, not an implemented OCR model. Target: CPU / 16 GB RAM, optional 4 GB VRAM. Read [shared engineering guide](00_Shared_Engineering_Guide.md) for repository, environment, APIs, jobs, testing and release. This project extends your Nepali OCR, multimodal learning and data annotation experience. The hard problems are low-resource text recognition, document diversity, provenance and safe review, not merely connecting a vision LLM to an upload button.

## 1. Product requirements and end-to-end behavior

Target users: authorized data-entry staff, archivists, researchers and small organizations digitizing forms. A user uploads a document image or PDF. NepDoc identifies page type, assesses image quality, locates text fields, recognizes Nepali/English text, maps fields to a typed schema, validates values, displays source crops and permits corrections. It exports approved structured records and a review audit. It must not infer missing personal information, verify citizenship authenticity, decide identity eligibility or match people across databases. A visually plausible OCR result is not proof of identity. Use synthetic demo forms, not authentic-looking counterfeit IDs or real personal records in the public repo.

| Release | Scope |
|---|---|
| MVP | Single page printed Nepali/English synthetic administrative form; one template; name, date, address and reference fields; manual review; JSON export |
| V1 | 3–5 authorized document layouts, scans and phone photos, layout localization, confidence calibration, batch review, approved CSV/JSON export |
| V2 | Handwritten field recognition (separate benchmark), unknown templates, invoices/certificates and optional LLM extraction assistance |

Support PNG/JPEG and limited PDFs, detect unreadable/corrupt/oversize inputs, multi-page ordering, unknown layout and missing fields. Batch jobs must be cancellable. Review screen shows original page, normalized page, bounding boxes, raw transcription, normalized value, validation flags and confidence. All sensitive fields reviewed before export, especially dates and identifiers. No unattended submission to external systems. No internet required for inference.

## 2. Architecture, technology and local setup

```mermaid
flowchart TD
 A[Upload or local import] --> B[Validate and isolate parser]
 B --> C[Render pages and estimate quality]
 C --> D[Orientation deskew crop normalize]
 D --> E[Document type and field localization]
 E --> F[Printed OCR or handwriting model]
 F --> G[Field mapping and validation]
 G --> H[Calibrated review priority]
 H --> I[Reviewer corrects and approves]
 I --> J[Versioned JSON CSV export]
 C --> K[Reject or request better scan]
```

| Layer | Implementation |
|---|---|
| Raster/PDF | Pillow, PyMuPDF or licensed equivalent; sandbox untrusted PDF decoding |
| Preprocessing | OpenCV, NumPy, Unicode utilities |
| Printed OCR | Tesseract 5, `nep` and `eng` data; pytesseract wrapper |
| Layout | template regions / OCR anchors baseline, then lightweight YOLO nano or torchvision detector |
| Handwriting | compact CRNN + CTC with grapheme/character vocabulary; optional transfer learning |
| Extraction | regex and schema/anchor rules; Pydantic; optional local LLM over OCR spans |
| Labeling | Label Studio or CVAT offline |
| Backend | FastAPI, SQLite and local private blob storage |
| UI | Streamlit pilot; React canvas or SVG overlays with coordinate transform |

Install common environment; `pip install opencv-python pillow pytesseract pypdf pymupdf numpy pandas scikit-learn rapidfuzz regex`. Select one PDF library and review its licensing for distribution. Install native Tesseract executable and language data from official docs for OS. Confirm `tesseract --version` and `tesseract --list-langs` include `nep` and `eng`. On Windows configure executable path explicitly, not via model-generated paths. [Tesseract language files](https://github.com/tesseract-ocr/tessdata_fast/blob/main/nep.traineddata) provide Nepali data; benchmark `tessdata_fast` vs `tessdata_best`, not presumed handwriting support. Add PyTorch/detector dependencies only for training stage. Review Ultralytics licensing if using its software or pretrained weights. Start all OCR on CPU; train one small detector at a time, batch 2–4 and image size 640 or smaller. Use cropped line images for handwriting; do not require a full-page VLM or concurrent GPU workloads.

## 3. Data acquisition, consent, and annotation

### 3.1 Build a dataset you can legally use

Phase A: generate 200–500 clearly marked synthetic forms using generic layouts, fictional names and addresses, non-real reference numbers, and licensed Nepali fonts. Use actual Devanagari shaping via a renderer that supports complex scripts (e.g. browser PDF, Pillow with RAQM where installed, or a shaping engine); validate that conjuncts and vowel signs render correctly. Create template metadata directly from layout geometry. Add controlled degradation: blur, JPEG, mild skew, contrast, paper texture, shadows, resolution variation and occlusion. Preserve transforms and do not generate realistic official security seals or templates for misuse. Separate synthetic form type from real identity verification.

Phase B: obtain authorized, consented, redacted scans or have volunteers write short invented field values on blank forms. Define written consent, allowed purpose, retention and deletion. No real IDs or scans in Git, external annotation SaaS, prompt logs or research release. Redaction may itself change OCR difficulty; report that limitation. Do not upload sensitive records to model-hosting services. Use public OCR datasets only if their script and license actually match your problem; Hindi handwriting is not a substitute for Nepali ground truth. Keep a corpus manifest and separate public synthetic test release from private restricted data.

| Annotation unit | Required label |
|---|---|
| Document | stable id, template id, version, source type, writer pseudonym, quality tags, consent class |
| Page | page number, dimensions, orientation, template type, transform |
| Region | polygon/box in original pixel coordinates, field type, printed/handwritten, language/script |
| Text line | exact Unicode transcription, unreadable markers, text direction |
| Field | raw transcription, canonical value if supported, date calendar, source region, ambiguity |

Label classes: `name`, `address`, `date_of_birth`, `document_reference`, `issue_date`, `other_text`, `unknown`. Prefer generic administrative fields; add real document-specific field schemas only with authorization and verified requirements. Guidelines: do not correct spelling in raw labels, retain punctuation and grapheme marks, use a separate normalized field. Two annotators independently annotate 10–20% and adjudicate disagreement. Review bounding boxes and exact strings. Store annotation tool export plus canonical JSONL. Split by original document and writer, and reserve whole template families for generalization tests. All augmented copies inherit parent split. Keep test labels unavailable to model training. Aim for 300–1,000 documents over time, including 100 held-out where feasible; small preliminary samples yield wide confidence intervals.

### 3.2 Canonical record schema

```json
{
  "document_id": "synthetic-001",
  "page": 1,
  "template_id": "generic-form-a",
  "image_size": [1200, 1600],
  "fields": [
    {"field": "name", "region": [110, 210, 450, 270], "raw": "राम शर्मा", "normalized": "राम शर्मा", "script": "Devanagari", "method": "printed_ocr", "confidence": null, "status": "needs_review"},
    {"field": "date_of_birth", "region": [110, 310, 320, 370], "raw": "२०५५/०१/१५", "normalized": "2055/01/15", "calendar": "BS", "status": "needs_review"}
  ]
}
```

Coordinates here are synthetic, not real document positions. Do not convert BS to AD unless calendar type is known and a verified converter supports the year with cross-checked tests. Keep raw date and calendar; never silently swap day/month or infer gender from name.

## 4. Page processing and localization

Implement `ingestion/validate.py`: verify MIME by content, limit compressed bytes, decoded pixel count (e.g. 20 MP), page count (e.g. 10) and raster size; prevent path traversal, unsafe archives and malicious PDF features. Use temporary files with restricted permissions, bounded parsing worker, no network. Hash raw bytes; preserve original. Apply EXIF orientation and record transform. For PDFs render at 200–300 DPI with cap; prefer extract embedded text only if quality checks and field offsets support it, otherwise OCR. Store page dimensions and matrix mapping processed to original.

`vision/preprocess.py`: compute blur heuristic using Laplacian variance (calibrate by resolution), brightness/contrast, orientation estimate; normalize size, optional perspective correction only if page corners reliably detected, deskew with Hough/projection or OCR orientation, preserve RGB/grayscale versions. Compare no processing, contrast enhancement and adaptive threshold on development data. Aggressive binarization may erase Devanagari marks; choose empirically. Retain quality flags, not an arbitrary universal threshold. If page unreadable, request rescan rather than hallucinate. Transform box coordinates back to the source; regression-test box alignment after rotation.

`vision/layout.py` baseline: classify template via header/anchor text and layout ratios, use expected field regions relative to recognized anchors. If template match uncertain, full-page OCR and manual region selection. A field may span multiple lines. Assign nearest label/value regions using vertical alignment, reading order and permitted region constraints. Maintain `template_version` and avoid hardcoded absolute pixels. For multiple templates add classifier based on layout/text features or compact CNN. Train YOLO nano only after the baseline fails; label boxes for field categories and create dataset YAML using group split directories. Example command after verifying chosen version and model license:

```bash
# Example, not a tested training run; substitute actual supported weights/config.
yolo detect train model=yolo11n.pt data=configs/fields.yaml imgsz=640 batch=2 epochs=50 patience=10 device=0
```

If GPU OOM reduce batch/size or train on CPU with a smaller sample; document trade-off. Evaluate mAP50/mAP50–95, per-field recall and IoU, plus downstream field exact-match. Detector success must improve final extraction, not only mAP. For tiny text use full-resolution crop with margins. Never discard raw crop.

## 5. OCR engine and handwriting pipeline

Implement `ocr/base.py` interface `recognize(image, lang, mode) -> tokens with text, box, engine score`. Tesseract baseline for printed lines: page segmentation mode 6 (block) or 7 (single line) as appropriate; compare `nep+eng` vs language-specific modes. Example:

```python
import pytesseract
from pytesseract import Output

# `crop` is a validated PIL image and language data is installed.
result = pytesseract.image_to_data(crop, lang='nep+eng', config='--psm 6',
                                  output_type=Output.DICT, timeout=20)
# Preserve raw tokens, original-space transformed boxes and non-negative engine scores.
```

Tesseract confidence is not a calibrated probability; invalid/negative scores indicate structural/non-word items. Group tokens by block/line in reading order; keep whitespace and original text. Compare CER/WER after agreed normalization, and report raw and normalized metrics. For mixed digits maintain a reversible Devanagari-to-ASCII mapping for numeric fields. NFC normalize; avoid removing combining marks indiscriminately. Handle Unicode grapheme clusters using a documented segmentation library; report whether CER uses code points or clusters.

Handwritten phase: gather separately consented synthetic transcriptions with multiple writers; segment lines or individual fields. Build `HandwritingDataset` from fixed-height 32–48 px grayscale crops with aspect ratio preserved and width padding. Create vocabulary from train only, reserve blank/unknown tokens, encode transcriptions consistently. Compact CNN -> sequence of column features -> bidirectional GRU/LSTM -> linear classifier -> CTC loss; use PyTorch `CTCLoss` with actual sequence lengths; filter or flag examples too long for the downsampled time dimension. Train with AdamW, modest augmentations and early stopping on dev CER. Greedy CTC decoding as baseline (collapse repeated labels before removing blanks), optional beam search with a permitted language lexicon evaluated separately. No dictionary correction of names without reviewer. Use writer-disjoint held-out set. Evaluate printed/handwritten independently; if insufficient training data, release handwriting as manual transcription only. A 4 GB GPU does not make a robust handwriting recognizer guaranteed.

## 6. Structured extraction and confidence gating

`extraction/mapper.py`: use template field labels and boxes, deterministic aliases (Nepali/English), relative positioning and expected schema. For each field store candidate text spans and provenance. `validators.py` checks required fields, date pattern and possible calendar range, length and safe normalization. Reference numbers remain strings, preserve leading zeros. Addresses may contain multiple administrative levels; avoid silently guessing district from text. Keep multiple candidates if ambiguous. Optional local LLM receives only necessary OCR tokens, allowed field names and span IDs; output constrained JSON `{field, span_ids, value}`. Code must reject generated values not recoverable from referenced text via explicitly approved normalization. No missing-value inference or private external LLM API.

Train a calibration model (logistic regression or isotonic if enough dev labels) using OCR score, localization score, quality flags, template match and validation outcomes against field correctness. Fit on development/calibration only. If data insufficient, use labelled heuristic `low/medium/high` priority. Evaluate Brier score, calibration curve and risk-coverage. High confidence does not skip mandatory review for sensitive fields. Report unknown vs missing vs invalid vs manually corrected. All edits create immutable versions with reviewer ID, old/new value, reason and timestamp. Final export requires explicit approval for current document hash/revision; stale approvals fail. Keep private audit metadata minimal and secure.

## 7. Backend, UI, storage and API

Schema: `documents(id, hash, kind, owner, retention_until)`, `pages(id, doc_id, original_path, processed_path, transform)`, `regions`, `ocr_runs(engine_version, config_hash)`, `field_candidates`, `field_revisions`, `review_sessions`, `exports`, `jobs`, `audit_events`. Local blob paths generated by server; no user-supplied filesystem paths. Encrypt disk or sensitive storage where necessary, restrict local account access, no raw text in logs. Delete derivatives, crops, caches and exports on retention expiry where applicable. Use a synthetic-only demo account.

| Route (prefix /api/v1) | Function |
|---|---|
| POST `/documents` | upload and queue validation/OCR |
| GET `/documents/{id}` | status, pages, quality flags, candidate field revisions |
| GET `/pages/{id}/image` | authorized page stream |
| POST `/fields/{id}/revisions` | correction, expected revision, reason |
| POST `/documents/{id}/approve` | reviewer approves specific revision |
| GET `/documents/{id}/export` | authorized approved JSON/CSV only |
| DELETE `/documents/{id}` | authorized retention/delete workflow |

Review UI: document list and quality filters; original/processed image with scalable overlay; keyboard tab navigation and Unicode-safe text editing; raw vs normalized side-by-side; click field highlights box; missing/uncertain flag; explicit reject/rescan; approve and export. Store coordinates normalized for display but source pixels for provenance. Use safe CSV quoting and formula-injection protection. Provide batch job progress based on processed pages, not time. Repository modules: `vision/`, `ocr/`, `extraction/`, `review/`, `data_synthesis/`, `evaluation/`. CLI goals `nepdoc generate-fixtures`, `import`, `ocr`, `train-layout`, `evaluate`, `serve`.

## 8. Experiments, tests, acceptance and development roadmap

Compare full-page Tesseract, preprocessing + Tesseract, template crop OCR, detector crop OCR, optional handwriting model and rule vs span-grounded LLM extraction. Same underlying pages across conditions. Metrics: detection recall/mAP, CER = edit distance / ground-truth characters, WER likewise words, field exact match, normalized field precision/recall/F1, missing/hallucinated field rate, review correction rate and time, abstention risk/coverage, latency/RAM. Handle empty ground truth separately and report denominators. Measure by script, field, document template, scan quality and printed/handwritten. Human adjudication for ambiguous strings. Bootstrap document/writer groups. Aim for >90% exact match on simple printed synthetic fields as a dev target only; real scans and handwriting are separate evaluations. All sensitive export/approval and deletion tests must pass. Research title candidate: *Layout-Aware and Confidence-Gated Nepali Document Information Extraction on Resource-Constrained Hardware*. Verify related work before claiming novelty.

Test fixtures: rotation 90/180, blur, low resolution, skew, mixed Nepali digits, unknown template, empty field, multi-line address, invalid date, old revision approval, corrupt PDF, oversized raster, unauthorized file access, malicious instructions in text, missing language pack, model offline, deletion/index purge, CSV formula prefix. Integration test synthetic page -> reviewed record -> export preserving field provenance. Regression test coordinate mapping and Unicode normalization idempotence.

| Week | Build order | Gate |
|---|---|---|
| 1 | Data policy, consent rules, schema, 20 synthetic pages, Tesseract smoke test | Verified Nepali rendering/reading; no real IDs |
| 2 | Ingestion, page transforms, quality and full-page OCR | Fixture box mapping and resource limits pass |
| 3 | Template anchors, field mapping, normalization | 50 dev pages with measured field accuracy |
| 4–5 | Annotation set, layout detector and crop OCR comparison | Split manifest; model improves held-out-dev field performance or retain baseline |
| 6 | Calibrate review, optional constrained extraction | No unsupported values accepted in fixture tests |
| 7 | API, React review screen, approved export, retention | User can correct and approve a complete page |
| 8–9 | Handwriting research pilot if data sufficient, otherwise improve printed quality | Writer-disjoint baseline; honest limitations |
| 10 | Frozen benchmark, resource tests, README, demo and release | Reproducible results, safe synthetic sample pack |

Deliver source generator (not fake official ID generator), anonymized annotation specification, exact OCR config, model/dataset cards, benchmark predictions, reviewer demo and documented privacy lifecycle. Do not promise production-grade identity processing. References: [Tesseract docs](https://tesseract-ocr.github.io/tessdoc/), [Nepali language data](https://github.com/tesseract-ocr/tessdata_fast/blob/main/nep.traineddata), [OpenCV](https://docs.opencv.org/), [Label Studio](https://labelstud.io/guide/), [CVAT](https://docs.cvat.ai/), [PyTorch CTC loss](https://docs.pytorch.org/docs/stable/generated/torch.nn.CTCLoss.html), [Unicode normalization](https://unicode.org/reports/tr15/). Verify licenses and version-specific APIs later. All example code/config is illustrative.
