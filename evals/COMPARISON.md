# Model comparison: per-document TRL extraction against hand labels

Generated 2026-12-15T03:46:51+00:00 by `python -m evals.compare_models` from the files in `evals/predictions/`.

## How to read this

- **Small sample.** 40 arXiv abstracts, each analysed several times per model. One abstract is 2-3 percentage points of accuracy, so differences of a few points are noise.
- **One labeller.** AI-assisted: an LLM applied LABELLING_GUIDE.md blind to the extraction model's output; reviewed by Abhimanyu Dutta (human), no changes. Rubric: `evals/LABELLING_GUIDE.md`. Agreement with these labels is agreement with one careful reading of the rubric, not ground truth.
- **Consensus TRL** is the median of a model's successful runs on an abstract; accuracy rows score that consensus on abstracts the labeller gave a TRL. Consistency is the share of abstracts where every run gave the same answer.
- **Not applicable (n/a)**: reviews, surveys and position papers the labeller marked as having no TRL. "Said n/a" counts papers where most runs answered n/a; a prompt without an n/a option (v1) always gives a TRL. Papers a model called n/a are left out of its accuracy columns, so read accuracy together with "TRL papers said n/a".
- **Commit** is the last commit that changed the prompt code (`intelligence.py`, `safeguards.py`, `config.py`, `llm_usage.py`) when the run was made; the prompt label and fingerprint identify what the model was asked.
- **Latency** is model time per document (all attempts, excluding rate-limit pacing and retry backoff). **Tokens** and **cost** include retries and rejected responses. Runs shared an API quota with other jobs, so failures and retries partly reflect load, not the model.

## Accuracy and consistency

| Model | Commit | Prompt | Abstracts scored | Exact TRL | Within ±1 | Same stage | Bias (model − human) | Consistency (identical / same stage) | N/A papers: said n/a / given a TRL | TRL papers said n/a | Technology recall |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.5-flash-lite | `1280190` | v2: rubric + n/a (`0a373ebf7d1a`) | 15/31 | 53% | 80% | 80% | -0.47 | 96% / 100% | 6/9 / 1/9 | 1/31 | 60% |
| gemini-3.5-flash-lite | `43759e3` | v1: forced TRL (`341490a7e324`) | 31/31 | 32% | 97% | 71% | +0.58 | 90% / 98% | 0/9 / 9/9 | 0/31 | 64% |
| gemini-3.8-flash | `43759e3` | v1: forced TRL (`341490a7e324`) | 5/31 | 60% | 100% | 100% | +0.00 | 80% / 100% | 0/9 / 0/9 | 0/31 | 87% |

**Partial runs** (fewer abstracts than labelled; not comparable with full rows until resumed with the command under Runs): gemini-3.5-flash-lite `1280190`: 23 of 40 abstracts; gemini-3.8-flash `43759e3`: 5 of 40 abstracts.

## Reliability, latency, tokens and cost

| Model | Commit | Prompt | Runs | Failure rate | Retries per run | Latency p50 / p95 (s) | Tokens per document (input / output / thinking / total) | Cost per 1,000 documents |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemini-3.5-flash-lite | `1280190` | v2: rubric + n/a (`0a373ebf7d1a`) | 65 | 0% (0) | 0.03 | 1.60 / 2.05 | 954 / 307 / 0 / 1,261 | standard: $1.05 · ₹97.63 |
| gemini-3.5-flash-lite | `43759e3` | v1: forced TRL (`341490a7e324`) | 120 | 0% (0) | 0.03 | 2.04 / 4.60 | 480 / 282 / 0 / 762 | standard: $0.85 · ₹78.67 |
| gemini-3.8-flash | `43759e3` | v1: forced TRL (`341490a7e324`) | 15 | 0% (0) | 0.40 | 25.02 / 95.17 | 466 / 276 / 612 / 1,355 | to 31 Dec 2026: $3.68 · ₹341.36<br>from 1 Jan 2027: $7.36 · ₹682.72 |

## Prices and exchange rate used

USD per 1M tokens, from https://aistudio.google.com/docs/pricing (checked 14 Dec 2026). The output price also applies to thinking tokens. Cost per 1,000 documents = mean cost of one document analysis (all attempts) × 1,000.

| Model | Period | Input | Output (incl. thinking) |
| --- | --- | --- | --- |
| gemini-3.5-flash-lite | standard | $0.30 | $2.50 |
| gemini-3.8-flash | to 31 Dec 2026 | $0.75 | $3.75 |
| gemini-3.8-flash | from 1 Jan 2027 | $1.50 | $7.50 |

INR at ₹92.7024 per USD: FBIL USD/INR reference rate, as republished in MSEI's RBI reference rate archive: https://www.msei.in/markets/Currency/Historical-Data/RBIReferenceRateArchives.aspx (rate for 11 Dec 2026).

## Runs

| File | Model | Commit | Prompt fingerprint | Last run (UTC) | Abstracts | Runs |
| --- | --- | --- | --- | --- | --- | --- |
| `gemini-3.5-flash-lite__1280190.json` | gemini-3.5-flash-lite | `1280190` | `0a373ebf7d1a` | 2026-12-15T03:45:20+00:00 | 23 | 65 |
| `gemini-3.5-flash-lite__43759e3.json` | gemini-3.5-flash-lite | `43759e3` | `341490a7e324` | 2026-12-15T03:24:28+00:00 | 40 | 120 |
| `gemini-3.8-flash__43759e3.json` | gemini-3.8-flash | `43759e3` | `341490a7e324` | 2026-12-15T03:37:27+00:00 | 5 | 15 |

The prompt fingerprint hashes the per-document prompt template, response schema and request settings, so two commits with the same fingerprint asked the model the same thing.

To add a (model, commit) combination, check out the commit and run `python -m evals.compare_models --run <model id> [<model id> ...]`; it resumes partial runs and rebuilds this file.

## Per abstract (consensus TRL; runs in brackets)

| arXiv id | Human | gemini-3.5-flash-lite v2: rubric + n/a `1280190` | gemini-3.5-flash-lite v1: forced TRL `43759e3` | gemini-3.8-flash v1: forced TRL `43759e3` |
| --- | --- | --- | --- | --- |
| http://arxiv.org/abs/2611.29983v1 | 5 | 4 (4, 4, 4) | 6 (6, 6, 6) | 4 (4, 4, 4) |
| http://arxiv.org/abs/2311.00309v2 | 2 | 2 (2, 2, 2) | 3 (3, 3, 3) | 2 (2, 2, 2) |
| http://arxiv.org/abs/0903.3448v1 | 2 | 3 (3, 3, 3) | 3 (3, 3, 3) | 2 (2, 2, 2) |
| http://arxiv.org/abs/2212.13089v3 | 2 | 2 (2, 2, 2) | 3 (3, 3, 3) | 2 (2, 2, 3) |
| http://arxiv.org/abs/1506.08458v3 | 1 | n/a (n/a, n/a, n/a) | 2 (2, 2, 2) | 2 (2, 2, 2) |
| http://arxiv.org/abs/2507.05180v4 | 7 | 4 (4, 4, 4) | 8 (7, 8, 8) | — (—) |
| http://arxiv.org/abs/1707.09430v1 | 2 | 2 (2, 2, 2) | 3 (3, 3, 3) | — (—) |
| http://arxiv.org/abs/2404.03580v5 | 5 | 3 (3, 3, 3) | 7 (7, 7, 7) | — (—) |
| http://arxiv.org/abs/2301.12635v1 | 4 | 4 (4, 4, 4) | 4 (4, 4, 4) | — (—) |
| http://arxiv.org/abs/2410.18550v1 | 4 | 4 (4, 4, 4) | 4 (4, 4, 4) | — (—) |
| http://arxiv.org/abs/1101.5556v2 | 1 | 1 (1, 1, 1) | 2 (2, 2, 2) | — (—) |
| http://arxiv.org/abs/1606.00335v2 | 3 | 2 (2, 2, 2) | 3 (3, 3, 3) | — (—) |
| http://arxiv.org/abs/2004.00308v2 | 4 | 2 (2, 2, 2) | 3 (3, 3, 3) | — (—) |
| http://arxiv.org/abs/2510.19712v2 | 2 | 3 (3, 3, 3) | 3 (3, 3, 3) | — (—) |
| http://arxiv.org/abs/1909.03838v2 | 4 | 4 (4, 4, 4) | 4 (4, 4, 4) | — (—) |
| http://arxiv.org/abs/1709.01787v2 | 6 | 6 (6, 5, 6) | 7 (7, 7, 7) | — (—) |
| http://arxiv.org/abs/2610.33467v1 | 4 | — (—) | 4 (4, 4, 4) | — (—) |
| http://arxiv.org/abs/2411.07569v1 | 3 | — (—) | 4 (4, 4, 4) | — (—) |
| http://arxiv.org/abs/1303.0093v1 | 4 | — (—) | 4 (4, 4, 4) | — (—) |
| http://arxiv.org/abs/2009.12192v1 | 9 | — (—) | 8 (8, 8, 8) | — (—) |
| http://arxiv.org/abs/2211.16366v1 | 8 | — (—) | 9 (8, 9, 9) | — (—) |
| http://arxiv.org/abs/2111.13463v2 | 3 | — (—) | 3 (3, 3, 3) | — (—) |
| http://arxiv.org/abs/2109.14357v1 | 3 | — (—) | 4 (4, 4, 4) | — (—) |
| http://arxiv.org/abs/1811.04224v1 | 3 | — (—) | 4 (4, 4, 4) | — (—) |
| http://arxiv.org/abs/2003.01277v3 | 3 | — (—) | 3 (3, 3, 3) | — (—) |
| http://arxiv.org/abs/2011.04547v1 | 4 | — (—) | 4 (4, 4, 4) | — (—) |
| http://arxiv.org/abs/1805.10339v1 | 3 | — (—) | 3 (3, 3, 3) | — (—) |
| http://arxiv.org/abs/2112.15454v4 | 2 | — (—) | 3 (3, 3, 3) | — (—) |
| http://arxiv.org/abs/2210.11745v1 | 3 | — (—) | 4 (4, 4, 4) | — (—) |
| http://arxiv.org/abs/2601.08405v1 | 3 | — (—) | 4 (4, 4, 4) | — (—) |
| http://arxiv.org/abs/2211.07569v1 | 3 | — (—) | 4 (4, 4, 4) | — (—) |
| http://arxiv.org/abs/2602.12608v2 | N/A | n/a (n/a, n/a, n/a) | 1 (1, 1, 2) | — (—) |
| http://arxiv.org/abs/1409.7741v1 | N/A | 2 (2, 2, 2) | 4 (4, 4, 4) | — (—) |
| http://arxiv.org/abs/2102.03323v2 | N/A | n/a (n/a, n/a, n/a) | 4 (4, 4, 4) | — (—) |
| http://arxiv.org/abs/1006.4854v1 | N/A | n/a (n/a, n/a, n/a) | 4 (4, 4, 4) | — (—) |
| http://arxiv.org/abs/2503.09748v1 | N/A | n/a (n/a, n/a) | 4 (3, 4, 4) | — (—) |
| http://arxiv.org/abs/1302.7081v1 | N/A | n/a (n/a) | 3 (3, 3, 3) | — (—) |
| http://arxiv.org/abs/2005.05024v1 | N/A | n/a (n/a, n/a) | 3 (3, 3, 3) | — (—) |
| http://arxiv.org/abs/1812.09628v1 | N/A | — (—) | 9 (9, 9, 9) | — (—) |
| http://arxiv.org/abs/2010.04101v1 | N/A | — (—) | 2 (2, 2, 2) | — (—) |
