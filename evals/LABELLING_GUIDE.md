# Labelling guide

You are labelling 40 real arXiv abstracts in `evals/labels/labelling_sheet.xlsx` so the
extraction can be scored for accuracy, not just reliability. Label **blind**: the sheet does
not show the model's answers, and you should not look them up before you finish.

Fill in the yellow columns (F–J) on the **Labels** sheet. Budget about 3 minutes per
abstract; when unsure, pick the closest level and mark confidence **L**.

## 1. Does a TRL apply? (column F: `Y` / `N`)

TRL describes how mature **one specific technology** is. Answer **N** when the paper does not
present a specific technology whose maturity you could judge:

- literature reviews, surveys, tutorials, roadmaps, position or white papers;
- pure social-science or policy studies;
- papers whose contribution is a dataset or benchmark only.

Otherwise answer **Y** and give a TRL.

## 2. TRL (column G: 1–9, blank if F is N)

Adapted from the NASA / EU Horizon definitions to what an abstract can show:

| TRL | Meaning | Typical evidence in an abstract |
| --- | --- | --- |
| 1 | Basic principles observed | Theory, fundamental physics or chemistry, analytical results only |
| 2 | Concept formulated | A method or design is proposed; no experiment yet, or only a toy example |
| 3 | Proof of concept | Lab experiment or simulation validates the key function; ML method on standard benchmarks |
| 4 | Validated in the lab | Components integrated into a working prototype, tested in the lab or offline on realistic data |
| 5 | Validated in a relevant environment | Tested with real-world data or conditions outside the lab (field data, real users, a real network) |
| 6 | Demonstrated in a relevant environment | A full prototype system demonstrated in a realistic pilot |
| 7 | Prototype in an operational environment | Running in the real setting for which it is intended, but not yet a finished product |
| 8 | System complete and qualified | Finished system tested and qualified for deployment |
| 9 | Proven in operation | Deployed and used in production at scale |

Rules of thumb: simulation-only work is usually 2–3; "we evaluate on dataset X" is usually 3–4;
"we deployed / piloted with N real users" is 5–7; "used in production by …" is 8–9.

## 3. Key technologies (column H)

Up to 5 specific technologies the paper is about, separated by `;`. Use the abstract's own
wording (`self-attention; Word2vec`, `blockchain; Internet of Drone Things`). Prefer specific
names over generic ones: write `wav2vec 2.0`, not `deep learning`; use a generic term only if
it is genuinely the paper's subject.

## 4. Confidence (column I: `H` / `M` / `L`) and notes (column J)

`H`: the abstract makes the answer clear. `M`: a reasonable reading. `L`: a guess. The score
report breaks accuracy down by confidence, so be honest here. Use notes for anything odd
(e.g. "abstract truncated", "two technologies at different maturity").

## When you're done

```bash
python -m evals.score_labels            # runs the model 3x per abstract, then scores (~10 min)
python -m evals.score_labels --rescore  # re-score saved predictions, no model calls
```

The report is written to `evals/LABELLED_REPORT.md`.
