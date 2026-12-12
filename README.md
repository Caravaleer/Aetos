# AETOS

AETOS collects recent arXiv papers (and optionally Google Patents results) for a technology
topic, uses Gemini to extract a Technology Readiness Level (TRL), technologies and
relationships from each abstract, stores the results in MongoDB, and serves them to a React
dashboard.

The project draws a hard line between two kinds of output:

| Output | Produced by | How it is checked |
|---|---|---|
| Per-document TRL, summary, technologies, relationships | Gemini | Pydantic schema (TRL integer 1..9), then every entity is looked up in the abstract; unmatched items are removed and a `grounding_score` is stored |
| Topic synthesis (summary, emerging signals, organizations) | Gemini | Same schema and grounding; each signal must cite numbered source abstracts and overlap the cited text |
| Publication S-curve | `analytics.py` (pandas) | Deterministic count of stored documents per year |
| TRL progression and trend | `analytics.py` (NumPy least squares) | Deterministic mean and linear fit over the model-assigned TRLs, clamped to 1..9 |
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
intelligence.py   Gemini prompts for per-document extraction and topic synthesis
analytics.py      S-curve, TRL progression, technology co-occurrence
worker.py         Celery task, job dispatch, job status
database.py       MongoDB upserts keyed by a deterministic SHA-256 doc_id
ingest.py         arXiv Atom API client
ingest_patents.py Google Patents scraper (Selenium, optional)
main.py           Command-line batch run without Celery or the API
aetos-dashboard/  React dashboard (Create React App)
tests/            pytest suite; runs without network, Gemini, MongoDB or Redis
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
| `GET /api/analytics/synthesis/<topic>` | `read:analytics` | `analytics` plus `synthesis`; `?include_synthesis=false` skips the Gemini call |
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
