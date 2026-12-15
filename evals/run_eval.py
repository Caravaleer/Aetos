"""Offline evaluation of per-document extraction on a fixed set of arXiv abstracts.

    python -m evals.run_eval            # calls the live model, writes REPORT.md
    python -m evals.run_eval --limit 3  # quick check on the first 3 abstracts

Runs ``intelligence.get_gemini_analysis`` (the production path: structured
output, Pydantic validation, grounding, retries, rate limiter) on every
abstract in ``fixtures/arxiv_abstracts.json`` and reports reliability figures:
schema-valid rate, grounding scores, share of extracted entities removed as
unsupported, TRL distribution (and how many papers were judged to have no
applicable TRL), retries, call latency and token usage.

There are no human labels, so this measures whether outputs are well-formed
and supported by the source text, not whether TRL judgements are correct.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

EVAL_DIR = Path(__file__).resolve().parent
FIXTURE_PATH = EVAL_DIR / "fixtures" / "arxiv_abstracts.json"
REPORT_PATH = EVAL_DIR / "REPORT.md"
RESULTS_PATH = EVAL_DIR / "results.json"


def percentile(values: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile (same definition as numpy's default)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    position = (len(ordered) - 1) * q / 100.0
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return float(ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower))


def _share(part: int, whole: int) -> float:
    return round(part / whole, 4) if whole else 0.0


def evaluate_document(doc: dict[str, Any], analyze: Any) -> dict[str, Any]:
    """Run ``analyze(abstract, usage=meter)`` on one fixture document and record the outcome."""
    from intelligence import analysis_succeeded
    from llm_usage import UsageMeter, record_to_dict

    meter = UsageMeter()
    started = time.perf_counter()
    result = analyze(doc["abstract"], usage=meter)
    wall = round(time.perf_counter() - started, 3)

    provenance = result.get("provenance") or {}
    # A review paper is a successful analysis with TRL None; success is the guardrail status.
    status = "ok" if analysis_succeeded(result) else result.get("guardrail_status", "error")
    return {
        "id": doc["id"],
        "topic": doc.get("topic"),
        "status": status,
        "error": result.get("error"),
        "TRL": result.get("TRL"),
        "trl_applicable": result.get("trl_applicable"),
        "trl_not_applicable_reason": result.get("trl_not_applicable_reason"),
        "grounding_score": result.get("grounding_score"),
        "guardrail_status": result.get("guardrail_status"),
        "entities_kept": len(provenance.get("verified_entities") or []),
        "entities_stripped": len(provenance.get("unverified_entities") or []),
        "stripped_entities": list(provenance.get("unverified_entities") or []),
        "relationships_kept": len(result.get("key_relationships") or []),
        "relationships_stripped": len(result.get("unverified_relationships") or []),
        "wall_time_s": wall,
        "calls": [record_to_dict(call) for call in meter.records],
    }


def compute_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per-document records from ``evaluate_document``. Pure; no I/O."""
    calls = [call for rec in records for call in rec["calls"]]
    responses = [c for c in calls if c["outcome"] in ("ok", "invalid")]
    valid = [c for c in responses if c["outcome"] == "ok"]
    attempted = [rec for rec in records if rec["calls"]]
    first_ok = [rec for rec in attempted if rec["calls"][0]["outcome"] == "ok"]
    ok_docs = [rec for rec in records if rec["status"] == "ok"]
    scores = [float(rec["grounding_score"]) for rec in ok_docs if rec["grounding_score"] is not None]
    latencies = [float(c["latency_s"]) for c in calls]

    entities_kept = sum(rec["entities_kept"] for rec in ok_docs)
    entities_stripped = sum(rec["entities_stripped"] for rec in ok_docs)
    rels_kept = sum(rec["relationships_kept"] for rec in ok_docs)
    rels_stripped = sum(rec["relationships_stripped"] for rec in ok_docs)
    retries = sum(max(0, len(rec["calls"]) - 1) for rec in records)

    def _tokens(key: str) -> int:
        return sum(int(c.get(key) or 0) for c in calls)

    # Records from before trl_applicable existed have no such key: treat them as applicable.
    not_applicable = [rec for rec in ok_docs if rec.get("trl_applicable") is False]
    trl_counts = Counter(rec["TRL"] for rec in ok_docs if rec.get("trl_applicable") is not False)
    return {
        "documents": len(records),
        "status_counts": dict(sorted(Counter(rec["status"] for rec in records).items())),
        "calls": len(calls),
        "api_errors": len(calls) - len(responses),
        "responses": len(responses),
        "schema_valid_responses": len(valid),
        "schema_valid_rate": _share(len(valid), len(responses)),
        "first_attempt_valid_rate": _share(len(first_ok), len(attempted)),
        "retries": retries,
        "documents_retried": sum(1 for rec in records if len(rec["calls"]) > 1),
        "grounding": {
            "min": round(min(scores), 4) if scores else 0.0,
            "p25": round(percentile(scores, 25), 4),
            "median": round(percentile(scores, 50), 4),
            "mean": round(statistics.fmean(scores), 4) if scores else 0.0,
            "max": round(max(scores), 4) if scores else 0.0,
            "status_counts": dict(sorted(Counter(rec["guardrail_status"] for rec in ok_docs).items())),
        },
        "entities": {
            "kept": entities_kept,
            "stripped": entities_stripped,
            "stripped_share": _share(entities_stripped, entities_kept + entities_stripped),
        },
        "relationships": {
            "kept": rels_kept,
            "stripped": rels_stripped,
            "stripped_share": _share(rels_stripped, rels_kept + rels_stripped),
        },
        "trl_distribution": {trl: trl_counts.get(trl, 0) for trl in range(1, 10)},
        "trl_not_applicable": len(not_applicable),
        "trl_not_applicable_reasons": dict(
            Counter(str(rec.get("trl_not_applicable_reason") or "unspecified") for rec in not_applicable)
        ),
        "latency_s": {
            "p50": round(percentile(latencies, 50), 3),
            "p95": round(percentile(latencies, 95), 3),
            "max": round(max(latencies), 3) if latencies else 0.0,
            "total": round(sum(latencies), 3),
        },
        "tokens": {
            "prompt": _tokens("prompt_tokens"),
            "output": _tokens("output_tokens"),
            "thoughts": _tokens("thoughts_tokens"),
            "total": _tokens("total_tokens"),
            "mean_per_document": round(_tokens("total_tokens") / len(attempted), 1) if attempted else 0.0,
        },
    }


def _trl_cell(rec: dict[str, Any]) -> str:
    if rec["status"] != "ok":
        return ""
    if rec.get("trl_applicable") is False:
        reason = rec.get("trl_not_applicable_reason")
        return f"n/a ({reason})" if reason else "n/a"
    return str(rec.get("TRL") or "")


def render_report(metrics: dict[str, Any], meta: dict[str, Any], records: list[dict[str, Any]]) -> str:
    g, e, r, lat, tok = (
        metrics["grounding"], metrics["entities"], metrics["relationships"],
        metrics["latency_s"], metrics["tokens"],
    )
    trl_row = " | ".join(str(metrics["trl_distribution"][t]) for t in range(1, 10))
    stripped = Counter(name for rec in records for name in rec["stripped_entities"])
    lines = [
        "# Extraction evaluation",
        "",
        f"- Run: {meta['run_at']}",
        f"- Model: `{meta['model']}`",
        f"- SDK: `google-genai {meta['sdk_version']}`",
        f"- Fixture: `{meta['fixture']}` ({metrics['documents']} arXiv abstracts across "
        f"{len(meta['topics'])} topics, fetched {meta['fixture_fetched_at']})",
        "- Command: `python -m evals.run_eval`",
        "",
        "One run, real API calls, no tuning between runs. There are no human labels, so these",
        "figures describe reliability (well-formed, source-supported output), not whether the",
        "model's TRL judgements are correct. Grounding is a lexical check against the abstract.",
        "",
        "## Results",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Documents analyzed / total | {metrics['status_counts'].get('ok', 0)} / {metrics['documents']} |",
        f"| Document outcomes | {', '.join(f'{k}: {v}' for k, v in metrics['status_counts'].items())} |",
        f"| Model calls (incl. retries) | {metrics['calls']} |",
        f"| Schema-valid responses | {metrics['schema_valid_responses']} / {metrics['responses']} "
        f"({metrics['schema_valid_rate']:.1%}) |",
        f"| First attempt returned a valid response | {metrics['first_attempt_valid_rate']:.1%} "
        "of documents |",
        f"| API errors (request failed, no response) | {metrics['api_errors']} |",
        f"| Retries | {metrics['retries']} (on {metrics['documents_retried']} documents) |",
        f"| Grounding score min / p25 / median / mean / max | {g['min']:.2f} / {g['p25']:.2f} / "
        f"{g['median']:.2f} / {g['mean']:.2f} / {g['max']:.2f} |",
        f"| Guardrail status | {', '.join(f'{k}: {v}' for k, v in g['status_counts'].items())} |",
        f"| Entities removed as unsupported | {e['stripped']} of {e['kept'] + e['stripped']} "
        f"({e['stripped_share']:.1%}) |",
        f"| Relationships removed as unsupported | {r['stripped']} of {r['kept'] + r['stripped']} "
        f"({r['stripped_share']:.1%}) |",
        f"| Call latency p50 / p95 / max | {lat['p50']:.2f} s / {lat['p95']:.2f} s / {lat['max']:.2f} s |",
        f"| Tokens prompt / output / thinking / total | {tok['prompt']:,} / {tok['output']:,} / "
        f"{tok['thoughts']:,} / {tok['total']:,} |",
        f"| Mean tokens per document | {tok['mean_per_document']:,.0f} |",
        "",
        "## TRL distribution",
        "",
        "| TRL | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | n/a |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        f"| Documents | {trl_row} | {metrics.get('trl_not_applicable', 0)} |",
        "",
        "n/a: the model judged that no TRL applies (literature review, survey, roadmap, position",
        "paper, policy study or dataset-only paper).",
        "",
        "## Entities removed by grounding",
        "",
    ]
    if stripped:
        lines.append("Extracted names that could not be matched in the abstract (count):")
        lines.append("")
        lines.extend(f"- {name} ({count})" for name, count in stripped.most_common(15))
    else:
        lines.append("None.")
    failures = [rec for rec in records if rec["status"] != "ok"]
    lines += ["", "## Documents not analyzed", ""]
    if failures:
        for rec in failures:
            error = str(rec["error"])
            error = error if len(error) <= 120 else error[:117] + "..."
            lines.append(f"- {rec['id']}: {rec['status']}: {error}")
    else:
        lines.append("None.")
    lines += [
        "",
        "## Per-document results",
        "",
        "| Topic | arXiv id | Status | TRL | Grounding | Calls | Tokens |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for rec in records:
        tokens = sum(int(c.get("total_tokens") or 0) for c in rec["calls"])
        grounding = f"{rec['grounding_score']:.2f}" if rec["status"] == "ok" else ""
        arxiv_id = str(rec["id"]).rsplit("/", 1)[-1]
        lines.append(
            f"| {rec['topic']} | {arxiv_id} | {rec['status']} | {_trl_cell(rec)} | {grounding} "
            f"| {len(rec['calls'])} | {tokens:,} |"
        )
    lines += ["", f"Raw per-call records: `{meta['results_file']}`.", ""]
    return "\n".join(lines)


def main() -> None:
    import config
    import intelligence

    parser = argparse.ArgumentParser(description="Evaluate per-document extraction on the fixture set.")
    parser.add_argument("--limit", type=int, default=None, help="Only evaluate the first N abstracts.")
    parser.add_argument(
        "--rerender",
        action="store_true",
        help="Rebuild REPORT.md from results.json without calling the model.",
    )
    args = parser.parse_args()

    if args.rerender:
        saved = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
        metrics = compute_metrics(saved["records"])
        REPORT_PATH.write_text(render_report(metrics, saved["meta"], saved["records"]), encoding="utf-8")
        print(f"Rebuilt {REPORT_PATH} from {RESULTS_PATH}")
        return

    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    documents = fixture["documents"][: args.limit] if args.limit else fixture["documents"]

    records = []
    for index, doc in enumerate(documents, start=1):
        record = evaluate_document(doc, intelligence.get_gemini_analysis)
        trl = "n/a" if record["trl_applicable"] is False else record["TRL"]
        print(f"[{index}/{len(documents)}] {record['status']} TRL={trl} {doc['title'][:60]}")
        records.append(record)

    from google.genai import version as genai_version

    meta = {
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": config.AETOS_GEMINI_MODEL,
        "sdk_version": genai_version.__version__,
        "fixture": FIXTURE_PATH.relative_to(EVAL_DIR.parent).as_posix(),
        "fixture_fetched_at": fixture.get("fetched_at"),
        "topics": fixture.get("topics", []),
        "results_file": RESULTS_PATH.relative_to(EVAL_DIR.parent).as_posix(),
    }
    metrics = compute_metrics(records)
    RESULTS_PATH.write_text(
        json.dumps({"meta": meta, "metrics": metrics, "records": records}, indent=2) + "\n", encoding="utf-8"
    )
    REPORT_PATH.write_text(render_report(metrics, meta, records), encoding="utf-8")
    print(json.dumps(metrics, indent=2))
    print(f"Wrote {REPORT_PATH} and {RESULTS_PATH}")


if __name__ == "__main__":
    main()
