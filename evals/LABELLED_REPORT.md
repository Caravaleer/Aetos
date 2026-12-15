# Labelled evaluation: TRL accuracy against hand labels

- Scored: 2026-12-15T03:21:04+00:00 · model `gemini-3.5-flash-lite` · 3 run(s) per abstract
- Labels: 40 abstracts; rubric `evals/LABELLING_GUIDE.md`
- Labelling: AI-assisted: an LLM applied LABELLING_GUIDE.md blind to the extraction model's output; reviewed by Abhimanyu Dutta (human), no changes
- 31 with a TRL, 9 marked not applicable

One labeller and a small sample: read these as indicative, not as a benchmark. If the labeller is a language model, this measures agreement between models, not correctness.

## TRL accuracy (model consensus = median of runs)

| Metric | All | High-confidence labels | Medium/low |
| --- | --- | --- | --- |
| Abstracts | 31 | 7 | 24 |
| Exact TRL | 32% | 29% | 33% |
| Within ±1 | 97% | 100% | 96% |
| Same stage (1-3 / 4-6 / 7-9) | 71% | 57% | 75% |
| Mean absolute error | 0.71 | 0.71 | 0.71 |
| Bias (model − human) | 0.58 | 0.71 | 0.54 |

Per-run exact accuracy (every run scored separately): 35%.

## Stage confusion (rows: human, columns: model)

| Human \ Model | research (1-3) | development (4-6) | deployment (7-9) |
| --- | --- | --- | --- |
| research (1-3) | 12 | 6 | 0 |
| development (4-6) | 1 | 7 | 2 |
| deployment (7-9) | 0 | 0 | 3 |

## Consistency across runs

- Abstracts with 2+ successful runs: 40
- All runs gave the identical TRL: 88%
- All runs in the same stage: 92%
- Mean spread (max − min TRL across runs): 0.28

## Papers where a TRL does not apply

Of the 9 papers the labeller marked not applicable (reviews, surveys, position papers), the model said not applicable for 0 and assigned a TRL to 9 (TRLs given: {1: 1, 4: 4, 3: 2, 9: 1, 2: 1}). It said not applicable for 0 of the 31 papers that do have a TRL; those are left out of the accuracy table above.

## Key technologies

Mean recall of the labeller's key technologies in the model's extracted technologies (per run): 65%. Matching uses the grounding normalisation plus containment or ≥50% token overlap.

## Per abstract

| arXiv id | Human | Model runs | Consensus | Confidence |
| --- | --- | --- | --- | --- |
| http://arxiv.org/abs/2611.29983v1 | 5 | 6, 6, 6 | 6 | M |
| http://arxiv.org/abs/2311.00309v2 | 2 | 2, 3, 3 | 3 | M |
| http://arxiv.org/abs/0903.3448v1 | 2 | 3, 3, 3 | 3 | L |
| http://arxiv.org/abs/2212.13089v3 | 2 | 3, 3, 3 | 3 | H |
| http://arxiv.org/abs/1506.08458v3 | 1 | 2, 2, 2 | 2 | M |
| http://arxiv.org/abs/2507.05180v4 | 7 | 8, 7, 8 | 8 | M |
| http://arxiv.org/abs/1707.09430v1 | 2 | 3, 3 | 3 | M |
| http://arxiv.org/abs/2404.03580v5 | 5 | 7, 7 | 7 | L |
| http://arxiv.org/abs/2301.12635v1 | 4 | 4, 4 | 4 | M |
| http://arxiv.org/abs/2410.18550v1 | 4 | 4, 4, 4 | 4 | M |
| http://arxiv.org/abs/1101.5556v2 | 1 | 2, 2, 2 | 2 | H |
| http://arxiv.org/abs/1606.00335v2 | 3 | 3, 3, 3 | 3 | L |
| http://arxiv.org/abs/2004.00308v2 | 4 | 3, 3, 3 | 3 | M |
| http://arxiv.org/abs/2510.19712v2 | 2 | 3, 3 | 3 | L |
| http://arxiv.org/abs/1909.03838v2 | 4 | 4, 4, 4 | 4 | M |
| http://arxiv.org/abs/1709.01787v2 | 6 | 7, 7, 7 | 7 | M |
| http://arxiv.org/abs/2610.33467v1 | 4 | 4, 4, 4 | 4 | M |
| http://arxiv.org/abs/2411.07569v1 | 3 | 4, 4, 4 | 4 | M |
| http://arxiv.org/abs/1303.0093v1 | 4 | 4, 4, 4 | 4 | M |
| http://arxiv.org/abs/2009.12192v1 | 9 | 8, 8, 8 | 8 | M |
| http://arxiv.org/abs/2211.16366v1 | 8 | 9, 9, 9 | 9 | M |
| http://arxiv.org/abs/2111.13463v2 | 3 | 3, 3, 3 | 3 | H |
| http://arxiv.org/abs/2109.14357v1 | 3 | 4, 4, 4 | 4 | H |
| http://arxiv.org/abs/1811.04224v1 | 3 | 4, 4, 4 | 4 | H |
| http://arxiv.org/abs/2003.01277v3 | 3 | 3, 3, 3 | 3 | M |
| http://arxiv.org/abs/2011.04547v1 | 4 | 4, 4, 4 | 4 | L |
| http://arxiv.org/abs/1805.10339v1 | 3 | 3, 3, 3 | 3 | H |
| http://arxiv.org/abs/2112.15454v4 | 2 | 3, 3, 3 | 3 | M |
| http://arxiv.org/abs/2210.11745v1 | 3 | 4, 4, 4 | 4 | M |
| http://arxiv.org/abs/2601.08405v1 | 3 | 4, 4, 4 | 4 | M |
| http://arxiv.org/abs/2211.07569v1 | 3 | 4, 4 | 4 | H |
| http://arxiv.org/abs/2602.12608v2 | N/A | 1, 1, 1 | 1 | H |
| http://arxiv.org/abs/1409.7741v1 | N/A | 4, 4, 4 | 4 | H |
| http://arxiv.org/abs/2102.03323v2 | N/A | 4, 3, 4 | 4 | H |
| http://arxiv.org/abs/1006.4854v1 | N/A | 4, 4, 4 | 4 | H |
| http://arxiv.org/abs/2503.09748v1 | N/A | 4, 3, 4 | 4 | H |
| http://arxiv.org/abs/1302.7081v1 | N/A | 3, 3 | 3 | H |
| http://arxiv.org/abs/2005.05024v1 | N/A | 3, 3, 3 | 3 | M |
| http://arxiv.org/abs/1812.09628v1 | N/A | 9, 2, 9 | 9 | H |
| http://arxiv.org/abs/2010.04101v1 | N/A | 2, 2, 2 | 2 | H |
