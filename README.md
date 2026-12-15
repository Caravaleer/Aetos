# AETOS: technology intelligence from arXiv papers

**[Live demo](https://aetos-dashboard.vercel.app)** · [Design doc](docs/ARCHITECTURE.md) · [Evaluation report](evals/REPORT.md) · [Prompt comparison](evals/COMPARISON.md)

AETOS fetches arXiv papers on a technology topic, uses the Gemini API to extract each paper's
technologies and Technology Readiness Level (TRL), or records that no TRL applies (reviews,
surveys, roadmaps and similar papers), checks every extracted name against the abstract, and computes adoption curves, TRL trends and technology co-occurrence with plain code.
The language model's only other job is a short topic synthesis in which every claim cites the
papers it came from.

![AETOS dashboard showing a stored analysis for photonics](docs/images/dashboard-light.png)

The demo is read-only: open any stored topic (photonics, quantum computing, solid state
batteries, drones) without signing in. Running a new analysis calls arXiv and the model, so it
needs the operator key.

### Results from the offline evaluation

One live run over 20 real arXiv abstracts ([full report](evals/REPORT.md)), `gemini-3.5-flash-lite`:

- 19/19 responses received were schema-valid; the 20th document failed on three upstream 503s.
- Grounding removed 1 of 107 extracted entities as unsupported (a LaTeX false positive, since fixed).
- Per-call latency p50 1.6 s, p95 6.6 s; about 750 tokens per document.

These measure reliability (well-formed, source-supported output). TRL correctness is measured
separately against 40 labelled abstracts ([prompt comparison](evals/COMPARISON.md)); on the same
model, rewriting the prompt with a TRL rubric and an explicit "not applicable" answer:

| `gemini-3.5-flash-lite`, 3 runs per abstract | Exact TRL | Within ±1 | Bias | Reviews/surveys correctly given no TRL | ₹ per 1,000 documents |
| --- | --- | --- | --- | --- | --- |
| v1 prompt: a TRL is always required | 32% | 97% | +0.58 | 0 of 9 | ₹78.67 |
| v2 prompt: rubric + "not applicable" | 57% | 83% | −0.43 | 8 of 9 | ₹96.54 |

v2 is right far more often and stops inventing TRLs for reviews, at about 23% more cost per
document (a longer prompt); it now leans low rather than high and is within ±1 less often. The
labels were drafted by an LLM applying [the rubric](evals/LABELLING_GUIDE.md) and reviewed by
a person, so they are one careful reading of the rubric, not ground truth; with 31 scorable
abstracts, one abstract is about 3 points.

### LLM engineering in this repo

- **Structured output, checked twice:** JSON constrained by a response schema derived from Pydantic
  models, then validated again (TRL integer 1..9, or null with `trl_applicable: false` and a
  reason for reviews, surveys and similar papers) before anything is stored.
- **Grounding:** every extracted entity and cited signal is matched against its source text
  (any script, including Devanagari; LaTeX formulas normalised); unsupported items are removed
  and a `grounding_score` is stored.
- **Cost and failure control:** shared rate limiter, exponential backoff with full jitter, a
  per-job retry budget, no retries on 4xx, per-call token and latency accounting.
- **Caching keyed on what matters:** the topic synthesis is reused until its source papers, the
  model, or the prompt (hashed template and schema) change. Read-only credentials never trigger a
  model call.
- **Separation of computed and generated output:** charts are deterministic; the API and the
  dashboard label model-generated content explicitly.

### History and credits

AETOS started in September 2025 as a team prototype with Kushagra Shukla
([@kushu30](https://github.com/kushu30)), who created the
[original repository](https://github.com/kushu30/Aetos); this repository is a fork of it. In
December 2026 it was reworked: the google-genai migration and schema-constrained output, the
safeguards and grounding, the synthesis cache, usage accounting, the evaluation harness, the
async job API, authentication, the Vercel deployment, and the redesigned dashboard with dark mode.

<p align="center"><img src="docs/images/dashboard-dark-charts.png" alt="Charts in dark mode" width="720"></p>

## How it works

The project draws a hard line between two kinds of output:

| Output | Produced by | How it is checked |
|---|---|---|
| Per-document TRL, summary, technologies, relationships | Gemini | Schema-constrained JSON output, then the Pydantic schema again (TRL integer 1..9, or null with `trl_applicable: false` and a reason), then every entity is looked up in the abstract; unmatched items are removed and a `grounding_score` is stored |
| Topic synthesis (summary, emerging signals, organizations) | Gemini | Same schema and grounding; each signal must cite numbered source abstracts and overlap the cited text. Cached until the source papers, model or prompt change |
| Publication S-curve | `analytics.py` (pandas) | Deterministic count of stored documents per year |
| TRL progression and trend | `analytics.py` (NumPy least squares) | Deterministic mean and linear fit over the model-assigned TRLs, clamped to 1..9; papers without an applicable TRL are left out and counted separately |
| Technology co-occurrence | `analytics.py` (NetworkX) | Deterministic pair counts over grounded technology names |

The API returns these in separate `analytics` (method `deterministic`) and `synthesis`
(method `model_generated`) objects, and the dashboard labels each card accordingly. Gemini is
never asked for chart data.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design and its limits.

## Layout

```text
api.py            Flask app factory and routes
auth.py           API key / demo token / JWT auth, scopes, topic validation, error envelope
safeguards.py     Input sanitization, schemas, grounding, backoff, rate limiter, retry budget
intelligence.py   Gemini calls (google-genai SDK, JSON output constrained by a response schema)
llm_usage.py      Per-call token and latency accounting
analytics.py      S-curve, TRL progression, technology co-occurrence
worker.py         Celery task, job dispatch, job status
database.py       MongoDB upserts keyed by a deterministic SHA-256 doc_id
ingest.py         arXiv Atom API client
ingest_patents.py Google Patents scraper (Selenium, optional)
main.py           Command-line batch run without Celery or the API
aetos-dashboard/  React dashboard (Create React App)
tests/            pytest suite; runs without network, Gemini, MongoDB or Redis
evals/            Offline evaluations: 20-abstract reliability run; 40 labelled abstracts, prompt comparison
```

`engine.py` and `index.html` are an earlier prototype (local transformers models and a
static page). Nothing imports them.

## Quick start (Docker Compose)

Requires Docker with Compose v2.24 or newer.

```bash
git clone https://github.com/Caravaleer/Aetos.git
cd Aetos
cp .env.example .env
# Edit .env: set GEMINI_API_KEY. To run analyses from the dashboard, also set
# AETOS_API_KEY and AETOS_JWT_SECRET to random strings.
docker compose up --build
```

| Service | Address |
|---|---|
| Dashboard | http://localhost:3000 |
| API | http://localhost:5000 (`GET /api/healthz`) |
| MongoDB | localhost:27017 |
| Redis | localhost:6379 |

All ports bind to 127.0.0.1. The dashboard is built with the read-only demo token
(`AETOS_DEMO_TOKEN`, default `local-demo-readonly`), so it can browse stored results
immediately. To start an analysis, paste `AETOS_API_KEY` into the dashboard's **Operator sign-in** form;
the dashboard exchanges it for a short-lived JWT, which requires `AETOS_JWT_SECRET`. Patent
scraping is disabled in the containers because the image has no Chrome.

## Local development

Python 3.11+ and Node 20+.

```bash
git clone https://github.com/Caravaleer/Aetos.git
cd Aetos
cp .env.example .env

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

You need a MongoDB reachable at `MONGO_URI`. For job dispatch, either run Redis and a worker:

```bash
celery -A worker.celery_app worker --loglevel=info
python api.py
```

or skip both by setting `SYNC_FALLBACK=true` in `.env`, which runs the pipeline inside the
`POST /api/analyze` request. That mode keeps job status in process memory and is only
suitable for a single-process dev server.

Dashboard:

```bash
cd aetos-dashboard
npm install
REACT_APP_DEMO_TOKEN=local-demo-readonly npm start
```

Batch run without the API:

```bash
python main.py --topic "quantum cryptography" --num-documents 10
```

## API

Every route except `/api/healthz` and `/api/auth/token` needs a credential when
`AETOS_REQUIRE_AUTH=true` (the default).

| Credential | Header | Scopes |
|---|---|---|
| `AETOS_API_KEY` | `X-API-Key: <key>` | `read:documents`, `read:analytics`, `write:analyze` |
| `AETOS_DEMO_TOKEN` | `Authorization: Bearer <token>` or `X-API-Key` | `read:documents`, `read:analytics` |
| JWT from `POST /api/auth/token` | `Authorization: Bearer <jwt>` | as requested when minted (default all) |

| Route | Scope | Notes |
|---|---|---|
| `GET /api/healthz` | none | MongoDB and Redis reachability |
| `POST /api/auth/token` | API key | Body `{"scopes": [...]}` optional; 503 if `AETOS_JWT_SECRET` unset |
| `GET /api/documents/<topic>` | `read:documents` | Up to `AETOS_QUERY_LIMIT` documents, newest first |
| `GET /api/topics` | `read:documents` | Analyzed topics that still match stored documents, newest first, with `document_count` (capped at `AETOS_QUERY_LIMIT`). A topic is recorded when an analysis run saves documents |
| `POST /api/analyze/<topic>` | `write:analyze` | Body `{"num_documents": 1..AETOS_MAX_DOCUMENTS}`. 202 with `job_id` and `status_url`; 200 with `result` when `SYNC_FALLBACK=true`; 503 if Redis is down |
| `GET /api/jobs/<job_id>` | `read:documents` | `state` is Celery's (`PENDING`, `STARTED`, `PROGRESS`, `SUCCESS`, `FAILURE`) |
| `GET /api/analytics/synthesis/<topic>` | `read:analytics` | `analytics` plus `synthesis`; `?include_synthesis=false` skips the synthesis. The synthesis is cached per topic and regenerated only when its source papers, the model or the prompt change, and only for credentials with `write:analyze`; read-only callers get the cached copy (`stale: true` if outdated) or `status: "not_generated"`. Includes `cached`, `stale`, `generated_at` and `usage` (model calls, tokens, latency) |
| `GET /api/analytics/scurve/<topic>` | `read:analytics` | |
| `GET /api/analytics/convergence/<topic>` | `read:analytics` | |
| `GET /api/analytics/trl_progression/<topic>` | `read:analytics` | |

Topics must be 1-100 characters from letters, digits, spaces and `- _ . +`. The value is
also passed through `re.escape` before it reaches MongoDB `$regex`, so `C++` matches literally.

Errors share one shape:

```json
{"error": {"type": "invalid_request_error", "code": "invalid_topic",
           "message": "...", "param": "topic", "request_id": "req_..."}}
```

Example:

```bash
curl -s -X POST http://localhost:5000/api/analyze/quantum%20sensing \
  -H "X-API-Key: $AETOS_API_KEY" -H "Content-Type: application/json" \
  -d '{"num_documents": 10}'
# {"job_id": "...", "status": "queued", "status_url": "/api/jobs/...", ...}

curl -s http://localhost:5000/api/jobs/<job_id> -H "Authorization: Bearer local-demo-readonly"
```

## Hosted demo (Vercel)

The hosted demo runs a reduced version of the architecture, chosen to fit free
serverless hosting:

| | Docker Compose (full) | Vercel (hosted demo) |
| --- | --- | --- |
| API | Flask behind gunicorn | Flask as one Vercel Function (`wsgi.py`, 300 s limit) |
| Jobs | Celery worker + Redis, `202` + `status_url` | Run inline in the request (`SYNC_FALLBACK=true`) |
| Sources | arXiv + Google Patents (Selenium) | arXiv only (`AETOS_ENABLE_PATENTS=false`) |
| Analysis size | up to `AETOS_MAX_DOCUMENTS` (100) | capped at 10 documents so a job finishes in time |
| Database | MongoDB container | MongoDB Atlas |
| Dashboard | nginx container | separate static Vercel project; `/api/*` is rewritten to the API |

The dashboard ships with a read-only demo token, so visitors can browse stored
analyses but cannot start new (paid) Gemini runs. Deployment config lives in
`vercel.json`, `.vercelignore`, `wsgi.py`, `[tool.vercel]` in `pyproject.toml`, and
`aetos-dashboard/vercel.json`.

## Evaluation

`evals/` measures the per-document extraction on a fixed set of 20 real arXiv abstracts
(four topics, fetched once with the pipeline's own `ingest.fetch_arxiv_data` and committed).
[evals/REPORT.md](evals/REPORT.md) is the output of one live run against
`gemini-3.5-flash-lite` with `google-genai` 3.9.0:

- 19 of 20 documents analyzed; the 20th failed after three `503 UNAVAILABLE` responses
  (model overloaded), so it is an availability failure, not a parsing one.
- 19 of 19 responses received were schema-valid; 5 requests failed at the API and 4 retries
  were spent.
- Grounding removed 1 of 107 extracted entities and 0 of 44 relationships; median grounding
  score 1.00 (minimum 0.89).
- Call latency p50 1.6 s, p95 6.6 s; 14,938 tokens in total, about 750 per document.

What this does and does not show: with schema-constrained output, malformed JSON was not
the failure mode in this run; upstream availability was. Grounding is a lexical check, so
high scores mean the extracted names appear in the abstract, not that the TRL is right;
there are no human labels for TRL. The fixture also exposes an ingestion weakness: none of
the five "solid state batteries" abstracts mentions batteries (three are about the SoLid
neutrino detector), because the arXiv relevance filter accepted any single topic word.
That is now fixed: every topic word must appear (query and filter). The fixture predates
the fix and is kept unchanged so this report stays reproducible.

```bash
python -m evals.run_eval              # live: needs GEMINI_API_KEY; rewrites REPORT.md
python -m evals.run_eval --rerender   # rebuild REPORT.md from results.json, no model calls
python -m evals.fetch_fixtures        # refetch the abstracts (changes the fixture)
```

### Labelled TRL accuracy and prompt comparison

A second set of 40 arXiv abstracts is labelled in `evals/labels/labelling_sheet.xlsx` with a
TRL, or "not applicable" for reviews, surveys and position papers (9 of 40), following
[evals/LABELLING_GUIDE.md](evals/LABELLING_GUIDE.md). `score_labels.py` runs a model three
times per abstract and keeps every run in `evals/predictions/<model>__<prompt commit>.json`;
`compare_models.py` scores each file (exact, within ±1, same stage, bias, consistency,
abstentions, latency, tokens and cost in USD and INR) into
[evals/COMPARISON.md](evals/COMPARISON.md). Runs are resumable, and a file is keyed by the
last commit that changed the prompt, so comparing a new prompt or model is one command:

```bash
python -m evals.compare_models --run gemini-3.5-flash-lite   # needs GEMINI_API_KEY
python -m evals.compare_models                               # rebuild COMPARISON.md only
```

## Tests and checks

```bash
ruff check .
pytest
python -c "import api; api.create_app()"   # imports without any service running

cd aetos-dashboard
npm test -- --watchAll=false
npm run build
```

The same commands run in GitHub Actions (`.github/workflows/ci.yml`), plus
`docker compose config` to validate the compose file.
