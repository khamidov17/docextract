DOCEXTRACT: DESIGN SPEC

One line: upload invoices and receipts (digital PDFs or scans); a LangGraph pipeline extracts structured fields with per-field confidence, checks the math, routes low-confidence documents to a human review screen, and learns from corrections. Measured on 300 labelled documents.

1. STACK
- Python 3.12, uv, FastAPI, LangChain + LangGraph (current releases), Pydantic v2, psycopg 3, pypdfium2 (render + text layer with word boxes), pdfplumber if needed, rapidocr-onnxruntime for OCR (no system tesseract), Pillow, reportlab (dataset generator), rapidfuzz, pydantic-settings.
- Postgres 16 in docker compose on host port 5434 (db docextract; tests use docextract_test and refuse any DB name not ending in _test). Job queue = Postgres table with FOR UPDATE SKIP LOCKED (no Redis). Files stored on local disk volume (STORAGE_DIR).
- Frontend: React + Vite + TypeScript in web/, served by FastAPI at /.
- ruff, mypy on src/, pytest, GitHub Actions. MIT.

2. LLM PROVIDERS (src/docextract/llm/)
get_chat_model(settings) -> LangChain BaseChatModel; LLM_PROVIDER = anthropic | openai | google | claude_cli | fake via init_chat_model; claude_cli is a BaseChatModel that calls the local `claude` CLI with tools, MCP servers and settings disabled, in a temp directory, and parses token usage; structured(model, Schema, messages) helper (native structured output for real providers, JSON-schema-in-prompt + parse + one repair retry for claude_cli/fake); LLM_CACHE disk cache in .cache/llm; per-call tokens and USD recorded; FakeChatModel for tests. Text only: the model receives extracted text with line/word layout, never images (keeps claude_cli usable).

3. SCHEMA (src/docextract/schema.py)
Document {doc_type: invoice|receipt|other, vendor_name, vendor_tax_id?, invoice_number?, issue_date (ISO), due_date?, currency (ISO 4217), bill_to_name?, subtotal, tax, total, line_items: [{description, quantity, unit_price, amount}]}. Money as Decimal strings. Extraction output also carries, per field, the source snippet the value came from.

4. DATASET (data/, generator in src/docextract/dataset/)
- `python -m docextract.dataset.generate --n 300 --seed 7` writes data/docs/*.pdf|png and data/labels/*.json (ground truth in the schema above).
- 25 synthetic vendors, 6 layout templates (classic table, two-column, minimal receipt, European style with VAT and comma decimals, multi-page with many line items, handwritten-looking font header), date formats (2026-03-04, 04/03/2026, 4 March 2026, Mar 4, 2026), currencies USD EUR GBP UZS JPY, discounts and shipping lines, some missing optional fields.
- 30% "scanned": rasterized at 150-200 dpi with slight rotation (≤2°), noise, blur, JPEG artifacts, saved as PNG/JPEG or image-only PDF.
- Split: 200 test, 100 dev (dev for prompt work and few-shot pool; report on test only). Generated files are committed only if total < 60 MB; otherwise commit the generator + seed and a 30-doc sample, and CI regenerates.

5. PIPELINE (src/docextract/pipeline/), entry build_graph() -> compiled LangGraph; State in state.py.
  a. load: detect type (pdf with text layer | image-only pdf | image).
  b. text: pdf text layer with word boxes via pypdfium2; if no text layer -> render and OCR with rapidocr (keep word boxes + OCR confidences). Output a layout-preserving text block plus a list of words {text, page, bbox, conf}.
  c. classify: doc_type.
  d. extract: structured Document + per-field source snippet. Prompt includes up to 3 few-shot examples from the corrections store for the same vendor (if any).
  e. validate (pure code): line item amount = qty*unit_price (±0.01), sum(amounts) = subtotal, subtotal + tax (+ shipping - discount if present) = total, dates parse and due >= issue, currency valid, total > 0. Produce a list of issues.
  f. repair: if issues, one re-extraction pass with the issues listed; keep the better result (fewer issues).
  g. confidence (pure code), per field 0..1 from: value found verbatim/fuzzy in source text, mean OCR confidence of the matched words, validation issues touching the field, agreement between first extract and repair when both ran. Also attach bbox of the matched words for highlighting.
  h. route: auto_approved if every required field ≥ AUTO_APPROVE_THRESHOLD (default 0.85) and no validation issues; else needs_review.
- Every node appends a trace event {node, ms, tokens, cost_usd}.

6. SERVICE (src/docextract/api/, src/docextract/worker.py)
- Tables: documents (id, filename, sha256 unique, status queued|processing|auto_approved|needs_review|approved|failed, doc_type, created_at, processed_at), extractions (document_id, version, data jsonb, confidence jsonb, boxes jsonb, issues jsonb, source machine|human, tokens, cost_usd, ms), corrections (document_id, field, old_value, new_value, vendor_name, created_at), jobs (Postgres queue: SKIP LOCKED, attempts, max 3, failed_at).
- API under /api, plus /healthz:
  POST /api/documents (multipart, many files; dedupe by sha256) -> [{id, status}]
  GET /api/documents?status=&q=&page= -> list with key fields + min confidence
  GET /api/documents/{id} -> latest extraction, confidence, boxes, issues, trace, history
  GET /api/documents/{id}/pages/{n}.png -> rendered page image
  PATCH /api/documents/{id} {fields: {...}, line_items?: [...]} -> stores corrections, new human extraction version, re-runs validation
  POST /api/documents/{id}/approve ; POST /api/documents/{id}/reprocess
  GET /api/export.csv and /api/export.json (approved + auto_approved)
  GET /api/stats -> counts by status, auto-approve rate, avg cost/latency
- `python -m docextract.worker` processes jobs; concurrency via WORKER_CONCURRENCY.

7. EVALS (evals/)
- `python -m evals.run --split test --concurrency 8 [--subset 40] [--config full|no_repair|no_fewshot] [--replay]`.
- Normalization: numbers to Decimal, dates to ISO, strings casefold + whitespace collapse; string fields match if rapidfuzz ratio ≥ 90.
- Metrics: per-field precision/recall/F1 and accuracy; document exact match (all header fields right); line-item F1 (match items by description fuzzy + amount); breakdown digital vs scanned and by template; validation pass rate; calibration table (accuracy per confidence bucket 0-0.5, 0.5-0.7, 0.7-0.85, 0.85-0.95, 0.95-1) and auto-approve precision and coverage at the threshold (target: auto-approved docs ≥ 98% exactly correct); p50/p95 latency, tokens and USD per document (OCR time reported separately).
- Learning-from-corrections experiment: pick 5 vendors with the worst dev accuracy, apply simulated human corrections on 3 dev docs each (from ground truth), rerun on those vendors' test docs, report before/after.
- Replay cache of the final runs in evals/cache/ (committed, gzipped) so CI runs the eval with no key; evals/baseline.json; CI eval-gate fails if field F1 drops > 0.02 or auto-approve precision drops below 0.97.
- Local runs use LLM_PROVIDER=claude_cli (haiku), LLM_CACHE=1. Iterate on the dev split / subset 40; one full test run per config at the end.

8. UI (web/)
- Upload page: drag-and-drop many files, live status list (poll /api/documents every 2s).
- Queue page: tabs by status, table with vendor, number, date, total, min confidence (colored), search.
- Review page: left = page image with highlighted boxes (hover a field highlights its box, click a box focuses the field); right = form of fields with confidence badges (green ≥0.85, amber 0.6-0.85, red <0.6), validation issues banner, editable line-items table, Save / Approve, keyboard shortcuts (j/k next/prev doc, a approve).
- Dashboard strip: auto-approve rate, docs today, avg cost per doc.
- Clean, professional look, light and dark mode.

8b. REPO LAYOUT
src/docextract/{config.py, llm/, schema.py, dataset/, pipeline/, db.py, worker.py, api/}, web/, data/, evals/, tests/, docs/, Dockerfile, docker-compose.yml (db + api + worker), .github/workflows/ci.yml (lint, mypy, tests with Postgres service, web build, eval-gate replay), pyproject.toml, .env.example, README.md, LICENSE.

9. README (written last)
Pitch, badges, screenshot/GIF of the review page, mermaid pipeline diagram, results tables (field F1, digital vs scanned, calibration + auto-approve precision/coverage, corrections experiment, cost/latency), "What I learned", quickstart, providers, limitations, MIT.
