"""Score the extraction against hand labels (TRL, applicability, key technologies).

    python -m evals.score_labels                       # run the configured model (3x per abstract), score
    python -m evals.score_labels --model gemini-3.8-flash   # another model, without editing config
    python -m evals.score_labels --runs 1              # fewer runs
    python -m evals.score_labels --rescore             # score saved predictions, no model calls

Labels come from ``labels/labelling_sheet.xlsx`` (see LABELLING_GUIDE.md); only rows with
column F filled in are scored. Predictions go to ``predictions/<model>__<prompt-commit>.json``
(one file per model and prompt commit, the last commit that changed the prompt code; with
run metadata and per-call tokens, latency and retries) and are saved after every run, so an
interrupted run resumes without repeating model calls. ``compare_models.py`` turns all
prediction files into ``COMPARISON.md``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import statistics
import subprocess  # noqa: S404 - only runs git with fixed arguments
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

EVAL_DIR = Path(__file__).resolve().parent
FIXTURE = EVAL_DIR / "fixtures" / "labelled_set.json"
SHEET_PATH = EVAL_DIR / "labels" / "labelling_sheet.xlsx"
PREDICTIONS_DIR = EVAL_DIR / "predictions"
# Single-file predictions from before per-model files; still scorable with --predictions.
LEGACY_PREDICTIONS_PATH = EVAL_DIR / "labelled_predictions.json"
REPO_DIR = EVAL_DIR.parent
# Files whose edits change what the model is asked or how its answer is judged.
PROMPT_FILES = ("intelligence.py", "safeguards.py", "config.py", "llm_usage.py")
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


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _git(*args: str, repo: Path = REPO_DIR) -> str:
    git = shutil.which("git")
    if not git:
        raise OSError("git not found")
    return subprocess.run(  # noqa: S603 - fixed git arguments, no shell
        [git, *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


def git_state(repo: Path = REPO_DIR) -> tuple[str, bool]:
    """(prompt commit, whether the prompt-affecting files have uncommitted edits).

    The prompt commit is the last commit that changed ``PROMPT_FILES``, not HEAD, so
    committing results or unrelated code does not start a new prediction file.
    """
    try:
        sha = _git("log", "-1", "--format=%h", "HEAD", "--", *PROMPT_FILES, repo=repo)
        sha = sha or _git("rev-parse", "--short", "HEAD", repo=repo)
        dirty = bool(_git("status", "--porcelain", "--untracked-files=no", "--", *PROMPT_FILES, repo=repo))
    except (OSError, subprocess.CalledProcessError):
        return "nogit", False
    return sha or "nogit", dirty


def head_commit() -> str | None:
    try:
        return _git("rev-parse", "--short", "HEAD") or None
    except (OSError, subprocess.CalledProcessError):
        return None


def safe_model_name(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", model).strip("-") or "model"


def predictions_path(model: str, commit: str, dirty: bool = False, directory: Path | None = None) -> Path:
    """``predictions/<model>__<commit>.json``; ``-dirty`` marks uncommitted prompt edits."""
    tag = f"{commit}-dirty" if dirty else commit
    return (directory or PREDICTIONS_DIR) / f"{safe_model_name(model)}__{tag}.json"


def prompt_fingerprint() -> str | None:
    """Short hash of the per-document prompt template, response schema and request config.

    Captured by sending a sample abstract through ``get_gemini_analysis`` with a stand-in
    client that records the request and fails (no network call), so it follows whatever the
    current code actually sends rather than a hand-maintained version number.
    """
    import logging

    try:
        import intelligence
        from safeguards import sanitize_abstract
    except ImportError:
        return None

    captured: dict[str, Any] = {}

    class _Models:
        def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
            captured.update(prompt=contents, config=config)
            raise RuntimeError("prompt fingerprint probe")

    class _Client:
        models = _Models()

    sample = " ".join(f"token{i}" for i in range(60))
    log = logging.getLogger(intelligence.__name__)
    level = log.level
    log.setLevel(logging.ERROR)
    try:
        intelligence.get_gemini_analysis(sample, 1, client=_Client(), sleep_fn=lambda _s: None)
    except Exception:  # noqa: S110 - a probe failure just means no fingerprint
        pass
    finally:
        log.setLevel(level)
    if "prompt" not in captured:
        return None
    template = str(captured["prompt"]).replace(sanitize_abstract(sample)["sanitized_text"], "{abstract}")
    material = template + "\n" + json.dumps(captured["config"], sort_keys=True, default=str)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]


def load_predictions(path: Path) -> dict[str, Any]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"meta": {}, "runs": {}}


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)  # an interrupt never leaves a half-written file


def run_once(intelligence: Any, abstract: str, max_retries: int | None = None) -> dict[str, Any]:
    """One analysis of one abstract, with every model attempt's tokens and latency."""
    import time

    from llm_usage import UsageMeter, record_to_dict

    meter = UsageMeter()
    started_at, started = _now(), time.perf_counter()
    result = intelligence.get_gemini_analysis(abstract, max_retries, usage=meter)
    calls = [record_to_dict(call) for call in meter.records]
    ok = intelligence.analysis_succeeded(result)
    return {
        "status": "ok" if ok else result.get("guardrail_status", "error"),
        "TRL": result.get("TRL"),
        "trl_applicable": result.get("trl_applicable", True),
        "trl_not_applicable_reason": result.get("trl_not_applicable_reason"),
        "technologies": list(result.get("technologies") or []) if ok else [],
        "error": None if ok else result.get("error"),
        "analysis_model": result.get("analysis_model"),
        "started_at": started_at,
        "wall_s": round(time.perf_counter() - started, 3),
        "attempts": len(calls),
        "calls": calls,
    }


def predict(
    labels: list[dict[str, Any]],
    runs: int,
    model: str | None = None,
    path: Path | None = None,
    max_retries: int | None = None,
    workers: int = 1,
) -> tuple[dict[str, Any], Path]:
    """Run the model ``runs`` times per labelled abstract, resuming from ``path`` if present.

    ``workers`` > 1 analyses that many abstracts at once (calls still pass through the
    process-wide rate limiter); useful for slow thinking models.
    """
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import config
    import intelligence

    model = model or config.AETOS_GEMINI_MODEL
    # intelligence reads config.AETOS_GEMINI_MODEL on every call, so this switches the model
    # for this process without touching the environment or config.py.
    config.AETOS_GEMINI_MODEL = model
    commit, dirty = git_state()
    fingerprint = prompt_fingerprint()
    path = path or predictions_path(model, commit, dirty)
    saved = load_predictions(path)
    meta = saved.setdefault("meta", {})
    if meta.get("model") not in (None, model):
        raise SystemExit(f"{path} was made with {meta['model']}, not {model}; move it aside first.")
    if meta.get("prompt_fingerprint") and fingerprint and meta["prompt_fingerprint"] != fingerprint:
        raise SystemExit(f"{path} was made with a different prompt ({meta['prompt_fingerprint']}, now "
                         f"{fingerprint}); commit the change or move the file aside first.")
    saved["meta"] = {
        **meta,
        "model": model,
        "git_commit": meta.get("git_commit") or commit,
        "head_commit": head_commit(),
        "git_dirty": meta.get("git_dirty", dirty),
        "prompt_fingerprint": meta.get("prompt_fingerprint") or fingerprint,
        "fixture": FIXTURE.relative_to(REPO_DIR).as_posix(),
        "runs_requested": max(runs, int(meta.get("runs_requested") or 0)),
        "created_at": meta.get("created_at") or _now(),
    }
    saved.setdefault("runs", {})
    print(f"Model {model} · commit {commit}{' (dirty)' if dirty else ''} · prompt {fingerprint} · {path}")
    documents = {d["id"]: d for d in json.loads(FIXTURE.read_text(encoding="utf-8"))["documents"]}
    lock = threading.Lock()

    def _document(index: int, label: dict[str, Any]) -> None:
        with lock:
            done = saved["runs"].setdefault(label["id"], [])
        while len(done) < runs:
            run = run_once(intelligence, documents[label["id"]]["abstract"], max_retries)
            with lock:
                done.append(run)
                saved["meta"]["updated_at"] = _now()
                _write_json(path, saved)
        outcomes = ["n/a" if _says_not_applicable(r) else r.get("TRL") or r["status"] for r in done]
        print(f"[{index}/{len(labels)}] {label['id']}: {outcomes}", flush=True)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for future in [pool.submit(_document, i, label) for i, label in enumerate(labels, start=1)]:
            future.result()
    return saved, path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--model", help="Model id for this run (default: config.AETOS_GEMINI_MODEL).")
    parser.add_argument("--predictions", type=Path,
                        help="Prediction file (default: predictions/<model>__<prompt-commit>.json).")
    parser.add_argument("--max-retries", type=int, help="Attempts per analysis (default: config).")
    parser.add_argument("--workers", type=int, default=1, help="Abstracts analysed concurrently.")
    parser.add_argument("--rescore", action="store_true", help="Score saved predictions without model calls.")
    args = parser.parse_args()

    labels, errors, unlabelled = read_labels()
    if errors:
        raise SystemExit("Fix these rows in the labelling sheet first:\n  " + "\n  ".join(errors))
    if not labels:
        raise SystemExit("No labelled rows yet (fill in column F of the Labels sheet).")
    print(f"{len(labels)} labelled rows ({unlabelled} not yet labelled)")

    if args.rescore:
        import config

        path = args.predictions or predictions_path(args.model or config.AETOS_GEMINI_MODEL, *git_state())
        if not path.exists():
            raise SystemExit(f"No predictions at {path}; pass --predictions or run without --rescore.")
        saved = load_predictions(path)
    else:
        saved, path = predict(labels, args.runs, args.model, args.predictions, args.max_retries,
                              args.workers)
    metrics = score(labels, {k: v[: args.runs] for k, v in saved["runs"].items()})
    meta = {
        "scored_at": _now(),
        "model": saved["meta"].get("model", "unknown"),
        "runs": args.runs,
        "labeller": read_labeller(),
    }
    REPORT_PATH.write_text(render_report(metrics, meta), encoding="utf-8")
    o = metrics["overall"]
    print(f"Exact {_pct(o['exact'])} · within ±1 {_pct(o['within_1'])} · stage {_pct(o['band'])} "
          f"· predictions: {path} · report: {REPORT_PATH}")


if __name__ == "__main__":
    main()
