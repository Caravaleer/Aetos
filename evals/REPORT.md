# Extraction evaluation

- Run: 2026-12-14T16:54:23+00:00
- Model: `gemini-3.5-flash-lite`
- SDK: `google-genai 3.9.0`
- Fixture: `evals/fixtures/arxiv_abstracts.json` (20 arXiv abstracts across 4 topics, fetched 2026-12-14T16:51:52+00:00)
- Command: `python -m evals.run_eval`

One run, real API calls, no tuning between runs. There are no human labels, so these
figures describe reliability (well-formed, source-supported output), not whether the
model's TRL judgements are correct. Grounding is a lexical check against the abstract.

## Results

| Metric | Value |
| --- | --- |
| Documents analyzed / total | 19 / 20 |
| Document outcomes | error: 1, ok: 19 |
| Model calls (incl. retries) | 24 |
| Schema-valid responses | 19 / 19 (100.0%) |
| First attempt returned a valid response | 85.0% of documents |
| API errors (request failed, no response) | 5 |
| Retries | 4 (on 3 documents) |
| Grounding score min / p25 / median / mean / max | 0.89 / 1.00 / 1.00 / 0.99 / 1.00 |
| Guardrail status | verified: 19 |
| Entities removed as unsupported | 1 of 107 (0.9%) |
| Relationships removed as unsupported | 0 of 44 (0.0%) |
| Call latency p50 / p95 / max | 1.60 s / 6.62 s / 8.84 s |
| Tokens prompt / output / thinking / total | 9,390 / 5,548 / 0 / 14,938 |
| Mean tokens per document | 747 |

## TRL distribution

| TRL | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Documents | 1 | 1 | 7 | 6 | 0 | 1 | 2 | 1 | 0 |

## Entities removed by grounding

Extracted names that could not be matched in the abstract (count):

- MoS2 (1)

## Documents not analyzed

- http://arxiv.org/abs/1101.5556v2: error: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in dema...

## Per-document results

| Topic | arXiv id | Status | TRL | Grounding | Calls | Tokens |
| --- | --- | --- | --- | --- | --- | --- |
| quantum key distribution | 2611.29983v1 | ok | 6 | 1.00 | 1 | 1,034 |
| quantum key distribution | 2311.00309v2 | ok | 3 | 1.00 | 1 | 792 |
| quantum key distribution | 0903.3448v1 | ok | 3 | 1.00 | 1 | 467 |
| quantum key distribution | 2212.13089v3 | ok | 3 | 1.00 | 1 | 608 |
| quantum key distribution | 1506.08458v3 | ok | 2 | 1.00 | 2 | 882 |
| solid state batteries | 2602.12608v2 | ok | 1 | 1.00 | 1 | 757 |
| solid state batteries | 2507.05180v4 | ok | 8 | 1.00 | 1 | 919 |
| solid state batteries | 1707.09430v1 | ok | 3 | 1.00 | 1 | 562 |
| solid state batteries | 2404.03580v5 | ok | 7 | 1.00 | 1 | 828 |
| solid state batteries | 1409.7741v1 | ok | 4 | 1.00 | 2 | 734 |
| integrated photonics | 2102.03323v2 | ok | 4 | 1.00 | 1 | 856 |
| integrated photonics | 1006.4854v1 | ok | 4 | 1.00 | 1 | 813 |
| integrated photonics | 2301.12635v1 | ok | 4 | 0.89 | 1 | 870 |
| integrated photonics | 2410.18550v1 | ok | 4 | 1.00 | 1 | 774 |
| integrated photonics | 1101.5556v2 | error |  |  | 3 | 0 |
| perovskite solar cells | 1606.00335v2 | ok | 3 | 1.00 | 1 | 686 |
| perovskite solar cells | 2004.00308v2 | ok | 3 | 1.00 | 1 | 770 |
| perovskite solar cells | 2510.19712v2 | ok | 3 | 1.00 | 1 | 943 |
| perovskite solar cells | 1909.03838v2 | ok | 4 | 1.00 | 1 | 980 |
| perovskite solar cells | 1709.01787v2 | ok | 7 | 1.00 | 1 | 663 |

Raw per-call records: `evals/results.json`.
