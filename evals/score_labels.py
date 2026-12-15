"""Score the extraction against hand labels (TRL, applicability, key technologies).

    python -m evals.score_labels             # run the model (3x per abstract), then score
    python -m evals.score_labels --runs 1    # fewer runs
    python -m evals.score_labels --rescore   # score saved predictions, no model calls

Labels come from ``labels/labelling_sheet.xlsx`` (see LABELLING_GUIDE.md); only rows with
column F filled in are scored. Predictions are saved to ``labelled_predictions.json`` after
every abstract, so an interrupted run resumes without repeating model calls.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

EVAL_DIR = Path(__file__).resolve().parent
FIXTURE = EVAL_DIR / "fixtures" / "labelled_set.json"
SHEET_PATH = EVAL_DIR / "labels" / "labelling_sheet.xlsx"
PREDICTIONS_PATH = EVAL_DIR / "labelled_predictions.json"
REPORT_PATH = EVAL_DIR / "LABELLED_REPORT.md"

BANDS = ("research (1-3)", "development (4-6)", "deployment (7-9)")


# ---------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------


def parse_label_row(values: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Turn one sheet row into a label, or return (None, error). Unlabelled rows return (None, None)."""
    applies_raw = str(values.get("applies") or "").strip().upper()
    if not applies_raw:
        return None, None
    if applies_raw not in {"Y", "N"}:
        return None, f"TRL applies must be Y or N, got {applies_raw!r}"
    applies = applies_raw == "Y"

    trl_raw = values.get("trl")
    trl = None
    if trl_raw not in (None, ""):
        try:
            trl = int(float(trl_raw))
        except (TypeError, ValueError):
            return None, f"TRL must be a number 1-9, got {trl_raw!r}"
        if not 1 <= trl <= 9:
            return None, f"TRL must be 1-9, got {trl}"
    if applies and trl is None:
        return None, "TRL applies is Y but no TRL given"
    if not applies and trl is not None:
        return None, "TRL applies is N but a TRL was given"

    techs = [t.strip() for t in str(values.get("technologies") or "").split(";") if t.strip()]
    confidence = str(values.get("confidence") or "").strip().upper() or "M"
    if confidence not in {"H", "M", "L"}:
        return None, f"Confidence must be H, M or L, got {confidence!r}"
    return {
        "id": values["id"],
        "applies": applies,
        "trl": trl,
        "technologies": techs[:5],
        "confidence": confidence,
        "notes": str(values.get("notes") or "").strip(),
    }, None


def read_labeller(path: Path | None = None) -> str:
    """Who produced the labels, from the 'Labelled by' row of the Instructions sheet."""
    from openpyxl import load_workbook

    ws = load_workbook(path or SHEET_PATH, read_only=True, data_only=True)["Instructions"]
    for a, b in ws.iter_rows(min_col=1, max_col=2, values_only=True):
        if str(a or "").strip().lower() == "labelled by" and str(b or "").strip():
            return str(b).strip()
    return "not recorded"


def read_labels(path: Path | None = None) -> tuple[list[dict[str, Any]], list[str], int]:
    """Return (labels, errors, unlabelled_count) from the workbook's Labels sheet."""
    from openpyxl import load_workbook

    path = path or SHEET_PATH

    ws = load_workbook(path, read_only=True, data_only=True)["Labels"]
    labels, errors, unlabelled = [], [], 0
    for index, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        if not row or not row[10]:
            continue
        values = {
            "id": row[10],
            "applies": row[5],
            "trl": row[6],
            "technologies": row[7],
            "confidence": row[8],
            "notes": row[9],
        }
        label, error = parse_label_row(values)
        if error:
            errors.append(f"row {index}: {error}")
        elif label is None:
            unlabelled += 1
        else:
            labels.append(label)
    return labels, errors, unlabelled


# ---------------------------------------------------------------------------
# Metrics (pure functions)
# ---------------------------------------------------------------------------


def band(trl: int) -> str:
    return BANDS[0] if trl <= 3 else BANDS[1] if trl <= 6 else BANDS[2]


def consensus_trl(trls: list[int]) -> int | None:
    """Median of the valid run TRLs (lower median on ties), or None if no run produced one."""
    valid = sorted(t for t in trls if isinstance(t, int) and 1 <= t <= 9)
    return valid[(len(valid) - 1) // 2] if valid else None


def technology_matches(human: str, model: str) -> bool:
    """Same normalisation as grounding; match on equality, containment, or token overlap."""
    from safeguards import _normalize_for_match

    h, m = _normalize_for_match(human), _normalize_for_match(model)
    if not h or not m:
        return False
    if h == m or f" {h} " in f" {m} " or f" {m} " in f" {h} ":
        return True
    h_tokens, m_tokens = set(h.split()), set(m.split())
    return len(h_tokens & m_tokens) / len(h_tokens | m_tokens) >= 0.5


def technology_recall(human: list[str], model: list[str]) -> float | None:
    if not human:
        return None
    found = sum(1 for h in human if any(technology_matches(h, m) for m in model))
    return found / len(human)


def _says_not_applicable(run: dict[str, Any]) -> bool:
    return run.get("trl_applicable") is False


def _rate(hits: int, total: int) -> float | None:
    return round(hits / total, 3) if total else None


def score(labels: list[dict[str, Any]], predictions: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Compute accuracy, consistency, applicability and technology metrics."""
    applicable, not_applicable, tech_recalls = [], [], []
    confusion = {h: Counter() for h in BANDS}
    for label in labels:
        runs = predictions.get(label["id"], [])
        ok_runs = [r for r in runs if r.get("status") == "ok"]
        # Each successful run answers either a TRL or "n/a" (older prediction files have no
        # trl_applicable field and always carry a TRL).
        answers = ["n/a" if _says_not_applicable(r) else r.get("TRL") for r in ok_runs]
        trls = [a for a in answers if a != "n/a"]
        model_na = bool(ok_runs) and answers.count("n/a") > len(ok_runs) / 2
        model_trl = None if model_na else consensus_trl(trls)
        for run in runs:
            if run.get("status") == "ok":
                recall = technology_recall(label["technologies"], run.get("technologies") or [])
                if recall is not None:
                    tech_recalls.append(recall)
        entry = {**label, "run_trls": trls, "answers": answers, "model_na": model_na, "model_trl": model_trl}
        (applicable if label["applies"] else not_applicable).append(entry)

    scored = [e for e in applicable if e["model_trl"] is not None]
    for e in scored:
        confusion[band(e["trl"])][band(e["model_trl"])] += 1

    def accuracy(rows: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rows)
        return {
            "n": n,
            "exact": _rate(sum(e["model_trl"] == e["trl"] for e in rows), n),
            "within_1": _rate(sum(abs(e["model_trl"] - e["trl"]) <= 1 for e in rows), n),
            "band": _rate(sum(band(e["model_trl"]) == band(e["trl"]) for e in rows), n),
            "mae": round(statistics.mean(abs(e["model_trl"] - e["trl"]) for e in rows), 2) if n else None,
            "bias": round(statistics.mean(e["model_trl"] - e["trl"] for e in rows), 2) if n else None,
        }

    multi = [e for e in applicable + not_applicable if len(e["answers"]) >= 2]
    numeric_multi = [e for e in multi if len(e["run_trls"]) >= 2]
    abstained = [e for e in applicable if e["model_na"]]
    per_run_total = sum(len(e["run_trls"]) for e in applicable)
    per_run_hits = sum(sum(t == e["trl"] for t in e["run_trls"]) for e in applicable)
    na_scored = [e for e in not_applicable if e["model_trl"] is not None]
    na_correct = [e for e in not_applicable if e["model_na"]]
    return {
        "labelled": len(labels),
        "applicable": len(applicable),
        "not_applicable": len(not_applicable),
        "missing_predictions": len(applicable) - len(scored) - len(abstained),
        "overall": accuracy(scored),
        "per_run_exact": _rate(per_run_hits, per_run_total),
        "by_confidence": {
            "H": accuracy([e for e in scored if e["confidence"] == "H"]),
            "M/L": accuracy([e for e in scored if e["confidence"] != "H"]),
        },
        "confusion": {h: dict(confusion[h]) for h in BANDS},
        "consistency": {
            "documents": len(multi),
            "identical_trl": _rate(sum(len(set(e["answers"])) == 1 for e in multi), len(multi)),
            "same_band": _rate(
                sum(len({a if a == "n/a" else band(a) for a in e["answers"]}) == 1 for e in multi), len(multi)
            ),
            "mean_range": round(
                statistics.mean(max(e["run_trls"]) - min(e["run_trls"]) for e in numeric_multi), 2
            )
            if numeric_multi
            else None,
        },
        "not_applicable_given_trl": {
            "count": len(na_scored),
            "of": len(not_applicable),
            "trls": dict(Counter(e["model_trl"] for e in na_scored)),
            "correctly_abstained": len(na_correct),
        },
        "abstained_on_applicable": len(abstained),
        "technology_recall": round(statistics.mean(tech_recalls), 3) if tech_recalls else None,
        "rows": applicable + not_applicable,
    }


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.0f}%"


def render_report(metrics: dict[str, Any], meta: dict[str, Any]) -> str:
    o, c, na = metrics["overall"], metrics["consistency"], metrics["not_applicable_given_trl"]
    lines = [
        "# Labelled evaluation: TRL accuracy against hand labels",
        "",
        f"- Scored: {meta['scored_at']} · model `{meta['model']}` · {meta['runs']} run(s) per abstract",
        f"- Labels: {metrics['labelled']} abstracts; rubric `evals/LABELLING_GUIDE.md`",
        f"- Labelling: {meta['labeller']}",
        f"- {metrics['applicable']} with a TRL, {metrics['not_applicable']} marked not applicable",
        "",
        "One labeller and a small sample: read these as indicative, not as a benchmark. If the "
        "labeller is a language model, this measures agreement between models, not correctness.",
        "",
        "## TRL accuracy (model consensus = median of runs)",
        "",
        "| Metric | All | High-confidence labels | Medium/low |",
        "| --- | --- | --- | --- |",
    ]
    h, ml = metrics["by_confidence"]["H"], metrics["by_confidence"]["M/L"]
    for key, name in (("n", "Abstracts"), ("exact", "Exact TRL"), ("within_1", "Within ±1"),
                      ("band", "Same stage (1-3 / 4-6 / 7-9)"), ("mae", "Mean absolute error"),
                      ("bias", "Bias (model − human)")):
        fmt = (lambda v: "n/a" if v is None else str(v)) if key in ("n", "mae", "bias") else _pct
        lines.append(f"| {name} | {fmt(o[key])} | {fmt(h[key])} | {fmt(ml[key])} |")
    lines += [
        "",
        f"Per-run exact accuracy (every run scored separately): {_pct(metrics['per_run_exact'])}.",
        "",
        "## Stage confusion (rows: human, columns: model)",
        "",
        "| Human \\ Model | " + " | ".join(BANDS) + " |",
        "| --- | " + " | ".join("---" for _ in BANDS) + " |",
    ]
    for human_band in BANDS:
        row = metrics["confusion"][human_band]
        lines.append(f"| {human_band} | " + " | ".join(str(row.get(b, 0)) for b in BANDS) + " |")
    lines += [
        "",
        "## Consistency across runs",
        "",
        f"- Abstracts with 2+ successful runs: {c['documents']}",
        f"- All runs gave the identical TRL: {_pct(c['identical_trl'])}",
        f"- All runs in the same stage: {_pct(c['same_band'])}",
        f"- Mean spread (max − min TRL across runs): {c['mean_range']}",
        "",
        "## Papers where a TRL does not apply",
        "",
        f"Of the {na['of']} papers the labeller marked not applicable (reviews, surveys, position "
        f"papers), the model said not applicable for {na['correctly_abstained']} and assigned a TRL to "
        f"{na['count']} (TRLs given: {na['trls'] or 'none'}). It said not applicable for "
        f"{metrics['abstained_on_applicable']} of the {metrics['applicable']} papers that do have a TRL; "
        "those are left out of the accuracy table above.",
        "",
        "## Key technologies",
        "",
        f"Mean recall of the labeller's key technologies in the model's extracted technologies "
        f"(per run): {_pct(metrics['technology_recall'])}. Matching uses the grounding normalisation "
        "plus containment or ≥50% token overlap.",
        "",
        "## Per abstract",
        "",
        "| arXiv id | Human | Model runs | Consensus | Confidence |",
        "| --- | --- | --- | --- | --- |",
    ]
    for e in metrics["rows"]:
        human = str(e["trl"]) if e["applies"] else "N/A"
        runs = ", ".join(str(a) for a in e["answers"]) or "—"
        consensus = "n/a" if e["model_na"] else (e["model_trl"] or "—")
        lines.append(f"| {e['id']} | {human} | {runs} | {consensus} | {e['confidence']} |")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Running the model
# ---------------------------------------------------------------------------


def _load_predictions() -> dict[str, Any]:
    if PREDICTIONS_PATH.exists():
        return json.loads(PREDICTIONS_PATH.read_text(encoding="utf-8"))
    return {"meta": {}, "runs": {}}


def predict(labels: list[dict[str, Any]], runs: int) -> dict[str, Any]:
    import config
    import intelligence

    saved = _load_predictions()
    model = config.AETOS_GEMINI_MODEL
    if saved["meta"].get("model") not in (None, model):
        raise SystemExit(f"{PREDICTIONS_PATH} was made with {saved['meta']['model']}; move it aside first.")
    saved["meta"] = {"model": model}
    documents = {d["id"]: d for d in json.loads(FIXTURE.read_text(encoding="utf-8"))["documents"]}
    for index, label in enumerate(labels, start=1):
        done = saved["runs"].setdefault(label["id"], [])
        while len(done) < runs:
            result = intelligence.get_gemini_analysis(documents[label["id"]]["abstract"])
            succeeded = intelligence.analysis_succeeded(result)
            status = "ok" if succeeded else result.get("guardrail_status", "error")
            done.append({"status": status, "TRL": result.get("TRL"),
                         "trl_applicable": result.get("trl_applicable", True),
                         "trl_not_applicable_reason": result.get("trl_not_applicable_reason"),
                         "technologies": list(result.get("technologies") or [])})
            PREDICTIONS_PATH.write_text(json.dumps(saved, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[{index}/{len(labels)}] {label['id']}: {[r['TRL'] for r in done]}")
    return saved


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--rescore", action="store_true", help="Score saved predictions without model calls.")
    args = parser.parse_args()

    labels, errors, unlabelled = read_labels()
    if errors:
        raise SystemExit("Fix these rows in the labelling sheet first:\n  " + "\n  ".join(errors))
    if not labels:
        raise SystemExit("No labelled rows yet (fill in column F of the Labels sheet).")
    print(f"{len(labels)} labelled rows ({unlabelled} not yet labelled)")

    saved = _load_predictions() if args.rescore else predict(labels, args.runs)
    metrics = score(labels, {k: v[: args.runs] for k, v in saved["runs"].items()})
    meta = {
        "scored_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": saved["meta"].get("model", "unknown"),
        "runs": args.runs,
        "labeller": read_labeller(),
    }
    REPORT_PATH.write_text(render_report(metrics, meta), encoding="utf-8")
    o = metrics["overall"]
    print(f"Exact {_pct(o['exact'])} · within ±1 {_pct(o['within_1'])} · stage {_pct(o['band'])} "
          f"· report: {REPORT_PATH}")


if __name__ == "__main__":
    main()
