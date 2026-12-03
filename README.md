# DocExtract

[![ci](https://github.com/khamidov17/docextract/actions/workflows/ci.yml/badge.svg)](https://github.com/khamidov17/docextract/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.12-blue)
![license](https://img.shields.io/badge/license-MIT-green)

Upload invoices and receipts (digital PDFs or scans). A LangGraph pipeline extracts structured fields with a
confidence score per field, checks the arithmetic, sends anything doubtful to a human review screen, and learns
from the corrections. Measured on 300 labelled synthetic documents (see [Results](#results)).

![Review page: page image with highlighted fields next to the editable form](docs/img/review.png)

Hovering a field highlights where it was read from; clicking a box jumps to the field. Edits re-run validation
(here a mistyped total trips the sum check) and save as a new `human` version.

![Review walkthrough](docs/img/review.gif)

| Queue | Dark mode |
| --- | --- |
| ![Queue](docs/img/queue.png) | ![Review, dark](docs/img/review-dark.png) |

## How it works

```mermaid
flowchart LR
    U[Upload<br/>PDF / PNG / JPEG] --> Q[(Postgres<br/>jobs table)]
    Q -->|SKIP LOCKED| W[Worker]
    subgraph Pipeline [LangGraph pipeline]
        direction LR
        L[load] --> T[text layer<br/>or OCR]
        T --> C[classify]
        C --> E[extract<br/>LLM + few-shot]
        E --> V[validate<br/>pure code]
        V -->|issues| R[repair<br/>one re-extract]
        R --> V2[confidence<br/>pure code]
        V -->|clean| V2
        V2 --> RT{route}
    end
    W --> Pipeline
    RT -->|all required fields >= threshold<br/>and no issues| A[auto_approved]
    RT -->|otherwise| N[needs_review]
    N --> H[Review UI<br/>highlighted boxes, edit, approve]
    H -->|corrections| F[(few-shot store)]
    F -.->|same vendor next time| E
```

- **Text, not images.** The model only sees extracted text with line and word layout (PDF text layer, or
  RapidOCR for scans). That keeps every provider usable, including the local `claude_cli` one.
- **Confidence is computed in code**, not asked from the model: whether the value is found verbatim or fuzzily in
  the source text, OCR word confidences, validation issues that touch the field, and agreement between the first
  extraction and the repair pass.
- **Validation is pure code**: line amount = quantity x unit price, line sum = subtotal, subtotal + tax
  (+ shipping - discount) = total, dates parse and due >= issue, currency is valid, total > 0.
- **Corrections feed back.** Every human edit is stored as a correction and as a new `human` extraction version.
  The next document from the same vendor gets up to three corrected examples in its prompt.
- **Queue is Postgres.** `FOR UPDATE SKIP LOCKED`, three attempts with backoff, stale-job recovery. No Redis.

## Results

Measured on the 200-document test split of the synthetic benchmark (300 documents, 30% scanned, 6 layouts, 25 vendors), with Claude Haiku through the `claude_cli` provider. The 100-document dev split was used for prompt work, the few-shot pool and picking the threshold. Full tables: [evals/REPORT.md](evals/REPORT.md), raw numbers: [evals/metrics.json](evals/metrics.json).

| metric | value |
|---|---|
| field F1 (micro, all header fields) | 0.994 |
| document exact match (every header field right) | 0.965 |
| line-item F1 | 0.947 |
| validation pass rate | 0.960 |
| auto-approve precision / coverage (threshold 0.85) | 1.000 / 0.840 |

**Digital vs scanned**

| kind | docs | field F1 | doc exact | line-item F1 |
|---|---|---|---|---|
| digital PDF | 136 | 1.000 | 1.000 | 1.000 |
| scanned (OCR) | 64 | 0.981 | 0.891 | 0.814 |

**Calibration** (confidence of every header field vs how often it was right)

| confidence | fields | accuracy |
|---|---|---|
| 0.00-0.50 | 31 | 0.871 |
| 0.50-0.70 | 21 | 0.762 |
| 0.70-0.85 | 21 | 0.952 |
| 0.85-0.95 | 292 | 0.990 |
| 0.95-1.00 | 1635 | 0.999 |

The low buckets are mostly optional fields that are absent (confidence is deliberately low when the text hints a value could exist), so they are right more often than their score says. The threshold of 0.85 was picked on dev as the cheapest setting with auto-approve precision of at least 0.98; on test it gave 168 of 200 documents auto-approved, all exactly correct. Lowering it to 0.5 lets one wrong document through (precision 0.989, coverage 0.88).

**Ablations (test)**

| config | field F1 | doc exact | validation pass | auto-approve precision / coverage | cost per doc |
|---|---|---|---|---|---|
| full | 0.994 | 0.965 | 0.960 | 1.000 / 0.840 | $0.0017 |
| no repair pass | 0.991 | 0.960 | 0.940 | 1.000 / 0.835 | $0.0012 |
| no few-shot | 0.992 | 0.950 | 0.945 | 0.982 / 0.845 | $0.0014 |

**Learning from corrections.** The 5 vendors with the worst dev accuracy got 3 corrected dev documents each (ground truth) as few-shot examples; their 38 test documents were re-run. Field F1 went from 0.984 to 0.995 and document exact match from 0.895 to 0.947. It is a small sample (about 2 documents flipped), so read it as a direction, not a precise effect size.

**Cost and latency** (full config, concurrency 6 on a busy laptop): p50 11.0 s and p95 28.3 s per document excluding OCR, dominated by the CLI call; OCR p50 2.7 s and p95 12.5 s on scanned files; about 6.6k tokens and $0.0017 per document, $0.34 for the whole test split.

**How to read these numbers**
- The benchmark is synthetic and fairly clean, so the headline is high; the useful signals are scanned vs digital, the calibration curve and the ablations. All remaining errors are on scanned files (OCR dropping spaces or misreading a character); digital PDFs are at 1.000.
- Invoice and tax-id numbers are compared exactly (alphanumerics only), stricter than the 90 fuzzy ratio used for names. Line-item descriptions are compared ignoring spaces because OCR drops them.
- Routing looks at header fields and validation issues, not at line-item confidence. Line-item arithmetic is already covered by validation (quantity x price, sum vs subtotal); line-item locate confidences are noisy and would cut coverage without catching extra errors.
- The few-shot pool for the full config is the dev split (a document never sees itself); the corrections experiment uses its own pool.
- CI replays the recorded model outputs in `evals/cache/` through the real pipeline (OCR, validation, confidence, routing) with no API key, and fails if field F1 drops by more than 0.02 or auto-approve precision falls below 0.97.

## What I learned

- Asking a model "how sure are you" is much less useful than checking whether its answer can be found in the
  source text and whether the numbers add up. The arithmetic checks catch most wrong totals on their own.
- The repair pass is cheap insurance: handing the model its own validation errors fixes many mistakes in one
  retry, and keeping "the better of the two" avoids making things worse.
- A boring Postgres queue is enough for this workload and makes the whole system one database and two processes.
- The review screen matters as much as the extractor: highlighting where each value came from turns
  verification into a glance instead of a search.

## Quickstart

Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 22, Docker.

```bash
# database
docker compose up -d db

# backend
uv sync
cp .env.example .env          # set LLM_PROVIDER and keys
uv run uvicorn docextract.api:create_app --factory --port 8000
uv run python -m docextract.worker      # in a second terminal

# frontend (served by the API once built; or use the Vite dev server with a proxy)
cd web && npm ci && npm run build        # then open http://localhost:8000
cd web && npm run dev                    # http://localhost:5173, proxies /api to :8000
```

Everything in containers (API on `API_PORT`, default 8000; the container cannot use the `claude_cli` provider):

```bash
export LLM_PROVIDER=anthropic ANTHROPIC_API_KEY=...
docker compose up --build
```

Generate the dataset and run the evaluation:

```bash
uv run python -m docextract.dataset.generate --n 300 --seed 7
uv run python -m evals.run --split test --concurrency 8
```

Tests need Postgres and only ever touch a database whose name ends in `_test`:

```bash
docker compose exec db psql -U docextract -c "CREATE DATABASE docextract_test"
uv run pytest
```

### API

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/documents` | multipart upload of many files, deduplicated by SHA-256 |
| GET | `/api/documents?status=&q=&page=` | list with key fields and minimum confidence |
| GET | `/api/documents/{id}` | latest extraction, confidence, boxes, issues, trace, history |
| GET | `/api/documents/{id}/pages/{n}.png` | rendered page image |
| PATCH | `/api/documents/{id}` | save corrections as a new human version and re-validate |
| POST | `/api/documents/{id}/approve` / `reprocess` | approve, or queue another run |
| GET | `/api/export.csv`, `/api/export.json` | approved and auto-approved documents |
| GET | `/api/stats` | counts by status, auto-approve rate, average cost and latency |

Review shortcuts: `j` / `k` next and previous document, `a` approve, `Ctrl/Cmd+S` save.

## Providers

`LLM_PROVIDER` is one of `anthropic`, `openai`, `google`, `claude_cli` or `fake`.

| Provider | Notes |
| --- | --- |
| `anthropic`, `openai`, `google` | native structured output, set the matching API key |
| `claude_cli` | shells out to the local `claude` CLI; handy for development without an API key |
| `fake` | deterministic canned responses, used by the tests |

`LLM_CACHE=1` caches calls on disk in `.cache/llm`. Costs and token counts are recorded per call and shown in the
pipeline trace on the review page.

## Limitations

- The dataset is synthetic: 25 vendors and 6 templates. Real-world layouts will be harder.
- Text-only extraction means a model never sees stamps, logos or handwriting that OCR misses.
- Single tenant, no authentication; files live on a local volume.
- Currencies other than the five in the dataset (USD, EUR, GBP, UZS, JPY) are validated but untested.

## License

MIT, see [LICENSE](LICENSE).
