# AETOS architecture

This document describes how AETOS is put together, why the boundaries sit where they do,
and what the current design does not handle.

## 1. Problem and constraints

AETOS turns a topic string into a set of analyzed documents and a few summary views. Two
properties drive the design:

1. **Most of the per-document data comes from an LLM.** TRL, summary, technologies and
   relationships are Gemini output. The system can bound and check that output but cannot
   make it correct.
2. **Analysis is slow.** A run fetches up to 100 documents and makes one Gemini call per
   document, subject to rate limits. It does not fit inside an HTTP request.

The earlier version had problems that follow directly from ignoring these: the topic
synthesis prompt asked Gemini to invent `mock_s_curve` and `mock_trl_progression` arrays
that were drawn as if they were data; `POST /api/analyze` ran the whole pipeline in the
request thread with `time.sleep(4.1)` per paper and `time.sleep(60)` on errors; raw topics
went into MongoDB `$regex`; there was no auth and CORS allowed any origin.

## 2. Components

```text
 Dashboard (React)                         CLI (main.py)
      |  X-API-Key / Bearer                     |
      v                                         v
 +-----------+   enqueue    +-------+    +---------------------------+
 | Flask API | -----------> | Redis | -> | Celery worker (worker.py) |
 |  api.py   |              +-------+    |   ingest -> extract ->    |
 |  auth.py  | <-- status --------------+|   ground -> upsert        |
 +-----------+                           +---------------------------+
      |  read                                    |  upsert by doc_id
      v                                          v
 +---------------------------------------------------------------+
 |                      MongoDB  documents                       |
 +---------------------------------------------------------------+
      |
      v
 analytics.py (pandas / NumPy / NetworkX), computed per request
```

| Module | Responsibility |
|---|---|
| `api.py` | App factory, routes, error handlers, CORS, request IDs |
| `auth.py` | Credential checks, scopes, topic and job-id validation, error envelope |
| `worker.py` | Celery task, dispatch (async or `SYNC_FALLBACK`), job status |
| `ingest.py`, `ingest_patents.py` | Source connectors (arXiv Atom API; Google Patents via Selenium) |
| `intelligence.py` | Gemini prompts and calls (`google-genai` SDK, schema-constrained JSON output) |
| `llm_usage.py` | Per-call token and latency records, aggregated per job and per synthesis |
| `safeguards.py` | Sanitization, schemas, grounding, backoff, rate limiter, retry budget |
| `analytics.py` | Deterministic aggregations over stored documents |
| `database.py` | Idempotent upserts and indexes |

The API process never calls Gemini during analysis. It calls Gemini in one place: the
optional synthesis on `GET /api/analytics/synthesis/<topic>`, which can be skipped with
`?include_synthesis=false`. That synthesis is cached (section 7), so repeated page views
reuse one model call until the topic's stored documents change.

## 3. Model output vs computed output

| Field | Source | Notes |
|---|---|---|
| `trl_applicable`, `trl_not_applicable_reason` | Gemini | False (with a short reason such as "literature review") when the paper presents no specific technology to rate; see 3.1 |
| `TRL`, `TRL_justification`, `strategic_summary` | Gemini | TRL is schema-checked to an integer in 1..9, or null when `trl_applicable` is false |
| `technologies`, `key_relationships`, `country`, `provider_company` | Gemini | Kept only if found in the abstract |
| `grounding_score`, `guardrail_status`, `provenance` | `safeguards.evaluate_grounding` | Deterministic |
| `analytics.s_curve` | `calculate_s_curve` | Count of stored documents per publication year |
| `analytics.trl_progression` | `calculate_trl_progression` | Yearly mean of model-assigned TRLs and a least-squares line, clamped to 1..9. Papers without an applicable TRL are left out; `scored_documents` and `not_applicable_documents` give the counts |
| `analytics.convergence` | `find_technology_convergence` | Per-document technology pairs, deduplicated case-insensitively, weighted by document count |
| `synthesis.*` | Gemini | Signals must cite sources; see 4.3 |

`trl_progression` deserves a caveat that the API states in `analytics.notes`: the
aggregation is deterministic, but its inputs are model judgements. A rising line means the
model scored newer abstracts higher, not that maturity was measured. The S-curve, likewise,
counts what AETOS fetched (at most `num_documents` per run, newest first), not the field's
total output, so it is an index of collection activity as much as of adoption.

### 3.1 When no TRL applies

A TRL rates one specific technology. Literature reviews, surveys, tutorials, roadmaps,
position and white papers, pure social-science or policy studies, and papers whose
contribution is only a dataset or benchmark have none, and forcing a number on them produced
results such as a 2018 review rated TRL 8. The extraction prompt therefore asks first whether
a TRL applies, using the same rules and the same 1–9 rubric as the hand-labelling guide
(`evals/LABELLING_GUIDE.md`, sections 1 and 2). The model returns `trl_applicable`; when it is
false, `TRL` must be null and `trl_not_applicable_reason` (for example "literature review")
is required, and when it is true, `TRL` must be an integer in 1..9 and the reason null. Any
other combination fails validation and is retried.

Such a paper is a successful analysis: it is stored, shown in the dashboard as
"TRL n/a · <reason>" instead of a meter, and left out of `trl_progression`. Callers therefore
decide success with `intelligence.analysis_succeeded` (the guardrail status), never by testing
`TRL`. Documents stored before this field existed have an integer TRL and no
`trl_applicable`; the API, analytics and dashboard all treat a missing field as applicable,
so no migration is needed. Re-analysing a topic overwrites the stored TRL fields.

## 4. Safeguards for model output

Applied in order to every Gemini call (`safeguards.py`).

Calls go through the `google-genai` SDK (`client.models.generate_content`). Each request sets
`response_mime_type="application/json"` and a `response_json_schema` derived from the
Pydantic model by `intelligence.response_schema_for`: `$ref`s are inlined, every property is
required, TRL is `anyOf` an integer with `minimum: 1, maximum: 9` or null, and keywords the API does not support
(`minLength`, `maxLength`, `default`) are dropped. The API then constrains decoding to that
shape, which removes most malformed responses before they arrive. It does not remove the
need for the checks below: string-length rules are not sent, the schema says nothing about
whether an entity is in the abstract, and the response is still untrusted input. Every
response is parsed and validated by the same Pydantic model and then grounded.

### 4.1 Input sanitization

Control and zero-width characters are removed, and known instruction-override phrasings
("ignore previous instructions", "system:", "set TRL to") are replaced and recorded in
`provenance.injection_patterns`. The abstract is placed inside `<abstract>` tags with an
instruction to treat it as data. Pattern matching only catches known phrasings; the
grounding step is what limits damage from anything it misses, because injected content
cannot introduce entities that are not in the source text.

### 4.2 Schema validation

`DocumentAnalysisSchema` and `TopicSynthesisSchema` (Pydantic v2) reject: TRL outside 1..9,
booleans, non-integral floats and non-numeric strings for TRL; a TRL that disagrees with
`trl_applicable` (a number on a not-applicable paper, null on an applicable one) or a missing
reason when no TRL applies; empty justifications and
summaries; malformed relationship triples. Lists are trimmed, deduplicated case-insensitively
and capped. A validation failure counts as a failed attempt and is retried, because a second
sample often parses.

### 4.3 Grounding

`evaluate_grounding` normalizes the source text and every candidate the same way: NFKC
Unicode folding (fullwidth forms, Unicode subscripts such as `MoS₂` -> `MoS2`), LaTeX markup
removed without a space (`MoS$_2$`, `\mathrm{MoS}_2` -> `MoS2`), case folding, and every
character that is not a letter, combining mark or digit in any script turned into a space.
Devanagari words therefore survive intact (vowel signs are combining marks); an earlier
ASCII-only rule deleted them. It then checks:

- **Entities** (`technologies`, `key_players`, `provider_company`, `country`): exact
  normalized phrase match, or for multi-word names at least 60% of significant tokens
  present (simple plural handling). Single-word names must match exactly.
- **Relationships**: both subject and object must pass the entity check.
- **Emerging signals** (synthesis only): abstracts are numbered `[1]..[n]` in the prompt and
  each signal must list the numbers it relies on. A signal is kept only if it cites at least
  one existing source and at least 40% of its significant tokens appear in the cited
  abstracts. The API resolves citation numbers to `doc_id`, title and URL.

Failing items are removed from the primary fields and listed under `unverified_*`.
`grounding_score` is passed checks / total checks. `guardrail_status` is `verified`
(>= 0.75 and no injection pattern seen), `partial` (>= 0.4) or `flagged`.

This is lexical matching. It catches invented organizations and technologies and citations
to the wrong abstract; it does not catch a correct entity used in a false claim, and it will
reject legitimate paraphrases or acronyms that the abstract spells out differently.

### 4.4 Retries and rate limits

- `retry_with_backoff`: up to `AETOS_MAX_RETRIES` attempts with full-jitter backoff,
  `sleep = uniform(0, min(max_delay, base * 2^attempt))`. `NonRetryableError` (missing API
  key or SDK, or an API `400/401/403/404`) is raised immediately; `429` and `5xx` are
  retried.
- `RateLimiter`: a token bucket shared by all threads in a process, set by
  `AETOS_LLM_REQUESTS_PER_MINUTE`. It replaces the fixed per-document sleep; a call waits
  only as long as needed to stay under the rate.
- `RetryBudget`: one per job (`AETOS_JOB_RETRY_BUDGET`). Without it, a job over N
  documents can make 3N calls against an upstream that is down. When the budget is spent,
  remaining documents get a single attempt each.

The limiter is per process. Two Celery worker processes each get the full rate; a shared
limit would need Redis-backed counters.

### 4.5 Usage accounting

Every attempt, including retries and responses rejected by validation, is recorded by
`llm_usage.UsageMeter` with its outcome (`ok`, `invalid`, `error`), request latency, and the
prompt, output, thinking and total token counts from the SDK's `usage_metadata`. A job's
result carries `llm_usage` (`calls`, `invalid_responses`, `failed_calls`, token totals,
`llm_latency_s`, the summed request time); a synthesis carries the same object as `usage`.
The dashboard shows these as e.g. "10 model calls · 12.4k tokens · 8.1 s". No prices are
computed.

### 4.6 Offline evaluation

`evals/run_eval.py` runs the production extraction path over 20 committed arXiv abstracts
(`evals/fixtures/`) and writes `evals/REPORT.md`: schema-valid rate, grounding-score
distribution, share of entities removed by grounding, TRL distribution (with a separate n/a
count for papers judged to have no applicable TRL), retries, latency p50/p95 and tokens. There are no human labels, so it measures reliability, not whether TRL
scores are right.

## 5. API security

- **Topic input**: 1-100 characters, letters, digits, spaces and `- _ . +`, enforced before
  any query. The value is also `re.escape`d before it is used in `$regex`. The allowlist
  removes regex syntax that enables catastrophic backtracking (`(a+)+$`) and the escape
  guarantees literal matching even for allowed characters (`.` and `+`).
- **Authentication**: `X-API-Key` compared with `hmac.compare_digest`; HS256 JWTs with
  required `sub`, `exp`, `iat`, `iss`; an optional read-only demo token. Unset secrets
  disable the corresponding mechanism instead of falling back to a default value.
- **Scopes**: `read:documents`, `read:analytics`, `write:analyze`. The demo token has the
  two read scopes, so an evaluator can browse but cannot spend Gemini quota.
- **CORS**: explicit `ALLOWED_ORIGINS`; `*` is rejected at startup.
- **Responses**: `X-Request-Id` on every response (client value accepted if well-formed),
  `nosniff`, `X-Frame-Options: DENY`, `Cache-Control: no-store`, and one error envelope:
  `{"error": {type, code, message, param, request_id}}`.

There is no per-client rate limiting on the API itself and no key rotation; both would be
needed before exposing it beyond a trusted network.

## 6. Jobs

`POST /api/analyze/<topic>` validates input, then:

- default: checks Redis reachability (250-500 ms TCP probe), enqueues
  `run_analysis_pipeline_task`, and returns `202` with `job_id`, `status_url` and a
  `Location` header. If Redis is unreachable it returns `503 job_queue_unavailable` rather
  than silently running a multi-minute job in the request.
- `SYNC_FALLBACK=true`: runs the pipeline inline and returns `200` with the result. Job
  records go to a bounded in-process dict so `GET /api/jobs/<id>` still works; with more
  than one server process this lookup can miss.

`GET /api/jobs/<id>` returns Celery state. Celery reports unknown IDs as `PENDING`, so a
mistyped ID looks like a queued job; fixing that requires a job table.

The pipeline result reports `fetched`, `candidates`, `analyzed`, `failed`, `last_error`,
`saved`, `avg_grounding_score`, `retries_remaining` and `llm_usage` (section 4.5), so a run
that saved nothing because Gemini was unreachable is distinguishable from one that found
nothing.

## 7. Storage

`doc_id` is `sha256(source | canonical URL)` with `http`/`https` normalized and arXiv
version suffixes removed, so `v1` and `v2` of a paper update one record. Without a URL it
falls back to `source | title | published`. Upserts use `$set` for content and
`$setOnInsert` for `created_at`; a unique index on `doc_id` enforces one record per
document. Timestamps are timezone-aware UTC.

The `syntheses` collection caches one topic synthesis per topic (`topic_key`, unique). Each
entry stores `input_hash`, a SHA-256 over the model name, the prompt version and the
`[doc_id, updated_at]` pairs of the abstracts sent to the model, in prompt order (the order
fixes citation numbers). The prompt version (`intelligence.SYNTHESIS_PROMPT_VERSION`) is a hash
of the prompt template and response schema, so editing either invalidates every cached
synthesis without a manual version bump.
A request recomputes the hash from the current documents: if it matches, the stored
synthesis is returned with `cached: true` and its original `generated_at` and `usage`;
otherwise the model is called and the entry is replaced. `save_to_db` updates `updated_at`
on every upsert, so re-analysing a topic invalidates its synthesis.

Generating calls the paid model API, so only credentials with `write:analyze` may trigger it.
Read-only callers (the public demo token) get the exact cached entry, or the latest cached
synthesis for the topic marked `stale: true` if its sources have changed, or
`status: "not_generated"`; they never cause a model call. A synchronous analysis builds the
synthesis for its topic before returning, so the demo has one to show. Only `status: ok`
results are cached. A cache read or write failure is logged and the request falls back to
generating. Two simultaneous misses for the same topic both call the model; the later write
wins.

## 8. Testing

`pytest` runs with no network, Gemini key, MongoDB or Redis:

- MongoDB is `mongomock`, injected via `create_app(db=...)` and `save_to_db(db=...)`.
- Gemini is a fake client with the SDK's `client.models.generate_content(...)` shape,
  passed to `intelligence` functions or patched in for `_get_client`.
- Celery dispatch and `AsyncResult` are monkeypatched; the broker URL points at a closed port.
- The rate limiter and backoff take injectable clocks and sleep functions.

`tests/test_safeguards.py` covers sanitization, schema bounds, grounding (including
citation checks), backoff bounds, the rate limiter and the retry budget.
`tests/test_analytics.py` covers the three analytics functions. `tests/test_api_security.py`
covers topic validation, regex escaping against real query behaviour, auth and scopes, CORS,
job dispatch in each mode, and the analytics response shape.
`tests/test_llm_structured_output.py` covers the derived response schemas, request shape,
parsing, non-retryable API errors and usage aggregation for a job.
`tests/test_synthesis_cache.py` covers cache hit, miss, invalidation and outage.
`tests/test_evals.py` covers the evaluation metrics.

## 9. Known limitations

- The evaluation has no human-labelled TRL scores, so it cannot measure accuracy.
- Grounding is lexical (section 4.3).
- Rate limiting is per process (section 4.4).
- Google Patents scraping depends on page markup and a local Chrome; it is disabled in the
  Docker image.
- `engine.py` and `index.html` are unused prototype files.
