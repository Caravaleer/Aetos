"""Compare models (and prompt versions) on the hand-labelled TRL set.

    python -m evals.compare_models                                   # rebuild COMPARISON.md
    python -m evals.compare_models --run gemini-3.5-flash-lite gemini-3.8-flash   # run, then rebuild

Every file in ``predictions/`` (written by ``score_labels.py``, one per model and prompt
commit) becomes one row, scored against ``labels/labelling_sheet.xlsx`` with the metric
functions in ``score_labels``. ``--run`` first runs the given models on the current
checkout (resuming any partial file for this commit), so adding a new (model, commit)
combination is one command.
"""

from __future__ import annotations

import argparse
import json
import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from evals import score_labels
from evals.score_labels import PREDICTIONS_DIR, PROMPT_FILES, score

EVAL_DIR = Path(__file__).resolve().parent
COMPARISON_PATH = EVAL_DIR / "COMPARISON.md"

# Readable names for prompt fingerprints (see score_labels.prompt_fingerprint). Unlisted
# fingerprints are shown as the bare hash; add a line here when a new prompt is compared.
PROMPT_LABELS = {
    "341490a7e324": "v1: forced TRL",
    "0a373ebf7d1a": "v2: rubric + n/a",
}

# ---------------------------------------------------------------------------
# Prices and exchange rate: the only place these numbers live.
# ---------------------------------------------------------------------------

PRICE_SOURCE = "https://aistudio.google.com/docs/pricing"
PRICE_CHECKED = "14 Dec 2026"


@dataclass(frozen=True)
class Price:
    """USD per 1M tokens. Output price applies to output and thinking tokens."""

    label: str
    input_usd_per_m: float
    output_usd_per_m: float


PRICES: dict[str, tuple[Price, ...]] = {
    "gemini-3.5-flash-lite": (Price("standard", 0.30, 2.50),),
    "gemini-3.8-flash": (
        Price("to 31 Dec 2026", 0.75, 3.75),
        Price("from 1 Jan 2027", 1.50, 7.50),
    ),
}

# FBIL USD/INR reference rate (the official reference rate, published by FBIL since July
# 2018 in place of the RBI) for 11 Dec 2026, the last business day before 14 Dec 2026.
USD_TO_INR = 92.7024
USD_TO_INR_DATE = "11 Dec 2026"
USD_TO_INR_SOURCE = (
    "FBIL USD/INR reference rate, as republished in MSEI's RBI reference rate archive: "
    "https://www.msei.in/markets/Currency/Historical-Data/RBIReferenceRateArchives.aspx"
)


def call_cost_usd(call: dict[str, Any], price: Price) -> float:
    """Cost of one model attempt. Failed requests report no tokens and cost nothing."""
    billed_output = int(call.get("output_tokens") or 0) + int(call.get("thoughts_tokens") or 0)
    return (int(call.get("prompt_tokens") or 0) * price.input_usd_per_m
            + billed_output * price.output_usd_per_m) / 1_000_000


def run_cost_usd(run: dict[str, Any], price: Price) -> float:
    """Cost of one document analysis, including retries and rejected responses."""
    return sum(call_cost_usd(call, price) for call in run.get("calls") or [])


def cost_per_1000(runs: list[dict[str, Any]], price: Price) -> dict[str, float] | None:
    """Mean cost per document analysis times 1,000, in USD and INR."""
    if not runs:
        return None
    usd = 1000 * statistics.mean(run_cost_usd(run, price) for run in runs)
    return {"usd": round(usd, 4), "inr": round(usd * USD_TO_INR, 2)}


# ---------------------------------------------------------------------------
# Metrics per prediction file
# ---------------------------------------------------------------------------


def percentile(values: list[float], p: float) -> float | None:
    """Linear-interpolated percentile (``p`` in 0..100)."""
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * p / 100
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def _tokens(run: dict[str, Any], key: str) -> int:
    return sum(int(call.get(key) or 0) for call in run.get("calls") or [])


def summarize_file(path: Path, labels: list[dict[str, Any]]) -> dict[str, Any]:
    """Score one prediction file and add reliability, latency, token and cost figures."""
    saved = json.loads(path.read_text(encoding="utf-8"))
    meta = saved.get("meta") or {}
    ids = {label["id"] for label in labels}
    predictions = {k: v for k, v in (saved.get("runs") or {}).items() if k in ids}
    runs = [run for doc_runs in predictions.values() for run in doc_runs]
    metrics = score(labels, predictions)

    ok_runs = [run for run in runs if run.get("status") == "ok"]
    # Model time per document: all attempts' request latency, excluding pacing and backoff.
    latencies = [sum(float(c.get("latency_s") or 0) for c in run["calls"]) for run in ok_runs
                 if run.get("calls")]
    with_calls = [run for run in runs if run.get("calls")]
    retries = [max(0, int(run.get("attempts") or 0) - 1) for run in with_calls]
    model = meta.get("model", "unknown")
    prices = PRICES.get(model, ())
    return {
        "file": path.name,
        "model": model,
        "commit": meta.get("git_commit", "unknown") + ("-dirty" if meta.get("git_dirty") else ""),
        "prompt": meta.get("prompt_fingerprint") or "unknown",
        "run_at": meta.get("updated_at") or meta.get("created_at") or "unknown",
        "documents": len(predictions),
        "runs": len(runs),
        "metrics": metrics,
        "failure_rate": round(1 - len(ok_runs) / len(runs), 3) if runs else None,
        "failed_runs": len(runs) - len(ok_runs),
        "retries_per_run": round(statistics.mean(retries), 3) if retries else None,
        "latency_p50": percentile(latencies, 50),
        "latency_p95": percentile(latencies, 95),
        "tokens": {
            key: round(statistics.mean(_tokens(run, key) for run in with_calls), 1) if with_calls else None
            for key in ("prompt_tokens", "output_tokens", "thoughts_tokens", "total_tokens")
        },
        "costs": [(price, cost_per_1000(with_calls, price)) for price in prices],
    }


def load_summaries(directory: Path, labels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    paths = sorted(directory.glob("*.json")) if directory.exists() else []
    return [summarize_file(path, labels) for path in paths]


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.0f}%"


def _num(value: float | None, digits: int = 2) -> str:
    return "n/a" if value is None else f"{value:,.{digits}f}"


def prompt_name(fingerprint: str) -> str:
    label = PROMPT_LABELS.get(fingerprint)
    return f"{label} (`{fingerprint}`)" if label else f"`{fingerprint}`"


def render_comparison(summaries: list[dict[str, Any]], labeller: str, labelled: int) -> str:
    lines = [
        "# Model and prompt comparison: per-document TRL extraction against hand labels",
        "",
        f"Generated {datetime.now(timezone.utc).isoformat(timespec='seconds')} by "
        "`python -m evals.compare_models` from the files in `evals/predictions/`.",
        "",
        "## How to read this",
        "",
        f"- **Small sample.** {labelled} arXiv abstracts, each analysed several times per model. One "
        "abstract is 2-3 percentage points of accuracy, so differences of a few points are noise.",
        f"- **One labeller.** {labeller.rstrip('.')}. Rubric: `evals/LABELLING_GUIDE.md`. Agreement "
        "with these labels is agreement with one careful reading of the rubric, not ground truth.",
        "- **Consensus TRL** is the median of a model's successful runs on an abstract; accuracy "
        "rows score that consensus on abstracts the labeller gave a TRL. Consistency is the share "
        "of abstracts where every run gave the same answer.",
        "- **Not applicable (n/a)**: reviews, surveys and position papers the labeller marked as "
        "having no TRL. \"Said n/a\" counts papers where most runs answered n/a; a prompt without an "
        "n/a option (v1) always gives a TRL. Papers a model called n/a are left out of its accuracy "
        "columns, so read accuracy together with \"TRL papers said n/a\".",
        "- **Commit** is the last commit that changed the prompt code "
        f"({', '.join(f'`{f}`' for f in PROMPT_FILES)}) when the run was made; the prompt label and "
        "fingerprint identify what the model was asked.",
        "- **Latency** is model time per document (all attempts, excluding rate-limit pacing and "
        "retry backoff). **Tokens** and **cost** include retries and rejected responses. Runs shared "
        "an API quota with other jobs, so failures and retries partly reflect load, not the model.",
        "",
        "## Accuracy and consistency",
        "",
        "| Model | Commit | Prompt | Abstracts scored | Exact TRL | Within ±1 | Same stage "
        "| Bias (model − human) | Consistency (identical / same stage) "
        "| N/A papers: said n/a / given a TRL | TRL papers said n/a | Technology recall |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for s in summaries:
        m, o, c = s["metrics"], s["metrics"]["overall"], s["metrics"]["consistency"]
        na = m["not_applicable_given_trl"]
        bias = "n/a" if o["bias"] is None else f"{o['bias']:+.2f}"
        lines.append(
            f"| {s['model']} | `{s['commit']}` | {prompt_name(s['prompt'])} | {o['n']}/{m['applicable']} | "
            f"{_pct(o['exact'])} | {_pct(o['within_1'])} | {_pct(o['band'])} | {bias} | "
            f"{_pct(c['identical_trl'])} / {_pct(c['same_band'])} | "
            f"{na['correctly_abstained']}/{na['of']} / {na['count']}/{na['of']} | "
            f"{m['abstained_on_applicable']}/{m['applicable']} | {_pct(m['technology_recall'])} |"
        )
    partial = [s for s in summaries if s["documents"] < labelled]
    if partial:
        lines += ["", "**Partial runs** (fewer abstracts than labelled; not comparable with full rows "
                  "until resumed with the command under Runs): "
                  + "; ".join(f"{s['model']} `{s['commit']}`: {s['documents']} of {labelled} abstracts"
                              for s in partial) + "."]
    lines += [
        "",
        "## Reliability, latency, tokens and cost",
        "",
        "| Model | Commit | Prompt | Runs | Failure rate | Retries per run | Latency p50 / p95 (s) "
        "| Tokens per document (input / output / thinking / total) | Cost per 1,000 documents |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for s in summaries:
        t = s["tokens"]
        costs = "<br>".join(
            f"{price.label}: ${cost['usd']:.2f} · ₹{cost['inr']:,.2f}" for price, cost in s["costs"] if cost
        ) or "price not listed"
        lines.append(
            f"| {s['model']} | `{s['commit']}` | {prompt_name(s['prompt'])} | {s['runs']} | "
            f"{_pct(s['failure_rate'])} "
            f"({s['failed_runs']}) | {_num(s['retries_per_run'])} | "
            f"{_num(s['latency_p50'])} / {_num(s['latency_p95'])} | "
            f"{_num(t['prompt_tokens'], 0)} / {_num(t['output_tokens'], 0)} / "
            f"{_num(t['thoughts_tokens'], 0)} / {_num(t['total_tokens'], 0)} | {costs} |"
        )
    lines += [
        "",
        "## Prices and exchange rate used",
        "",
        f"USD per 1M tokens, from {PRICE_SOURCE} (checked {PRICE_CHECKED}). The output price also "
        "applies to thinking tokens. Cost per 1,000 documents = mean cost of one document analysis "
        "(all attempts) × 1,000.",
        "",
        "| Model | Period | Input | Output (incl. thinking) |",
        "| --- | --- | --- | --- |",
    ]
    for model in dict.fromkeys(s["model"] for s in summaries):
        for price in PRICES.get(model, ()):
            lines.append(f"| {model} | {price.label} | ${price.input_usd_per_m:.2f} | "
                         f"${price.output_usd_per_m:.2f} |")
    lines += [
        "",
        f"INR at ₹{USD_TO_INR} per USD: {USD_TO_INR_SOURCE} (rate for {USD_TO_INR_DATE}).",
        "",
        "## Runs",
        "",
        "| File | Model | Commit | Prompt fingerprint | Last run (UTC) | Abstracts | Runs |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for s in summaries:
        lines.append(f"| `{s['file']}` | {s['model']} | `{s['commit']}` | `{s['prompt']}` | {s['run_at']} | "
                     f"{s['documents']} | {s['runs']} |")
    lines += [
        "",
        "The prompt fingerprint hashes the per-document prompt template, response schema and request "
        "settings, so two commits with the same fingerprint asked the model the same thing.",
        "",
        "To add a (model, commit) combination, check out the commit and run "
        "`python -m evals.compare_models --run <model id> [<model id> ...]`; it resumes partial runs "
        "and rebuilds this file.",
        "",
        "## Per abstract (consensus TRL; runs in brackets)",
        "",
        "| arXiv id | Human | "
        + " | ".join(f"{s['model']} {PROMPT_LABELS.get(s['prompt'], s['prompt'])} `{s['commit']}`"
                     for s in summaries) + " |",
        "| --- | --- | " + " | ".join("---" for _ in summaries) + " |",
    ]
    rows_by_summary = [{row["id"]: row for row in s["metrics"]["rows"]} for s in summaries]
    ids = [row["id"] for row in summaries[0]["metrics"]["rows"]] if summaries else []
    for doc_id in ids:
        first = rows_by_summary[0][doc_id]
        human = str(first["trl"]) if first["applies"] else "N/A"
        cells = []
        for rows in rows_by_summary:
            row = rows.get(doc_id)
            if row is None:
                cells.append("—")
                continue
            consensus = "n/a" if row["model_na"] else row["model_trl"] or "—"
            cells.append(f"{consensus} ({', '.join(str(a) for a in row['answers']) or '—'})")
        lines.append(f"| {doc_id} | {human} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", nargs="+", metavar="MODEL", default=[],
                        help="Run these models on the current checkout first (resumable).")
    parser.add_argument("--runs", type=int, default=3, help="Runs per abstract with --run.")
    parser.add_argument("--max-retries", type=int, help="Attempts per analysis with --run (default: config).")
    parser.add_argument("--workers", type=int, default=1, help="Abstracts analysed concurrently with --run.")
    args = parser.parse_args()

    labels, errors, _ = score_labels.read_labels()
    if errors:
        raise SystemExit("Fix these rows in the labelling sheet first:\n  " + "\n  ".join(errors))
    for model in args.run:
        score_labels.predict(labels, args.runs, model=model, max_retries=args.max_retries,
                             workers=args.workers)

    summaries = load_summaries(PREDICTIONS_DIR, labels)
    if not summaries:
        raise SystemExit(f"No prediction files in {PREDICTIONS_DIR}; run with --run <model> first.")
    COMPARISON_PATH.write_text(
        render_comparison(summaries, score_labels.read_labeller(), len(labels)), encoding="utf-8"
    )
    for s in summaries:
        o = s["metrics"]["overall"]
        print(f"{s['model']} @ {s['commit']}: exact {_pct(o['exact'])}, within ±1 {_pct(o['within_1'])}, "
              f"failures {_pct(s['failure_rate'])}")
    print(f"Wrote {COMPARISON_PATH}")


if __name__ == "__main__":
    main()
