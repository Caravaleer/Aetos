"""Model comparison: costs, prediction files and the comparison report (offline)."""

from __future__ import annotations

import json

import pytest

from evals import compare_models, score_labels
from evals.compare_models import Price, call_cost_usd, cost_per_1000, percentile, render_comparison


def _call(prompt=0, output=0, thoughts=0, outcome="ok", latency=1.0):
    return {"outcome": outcome, "latency_s": latency, "prompt_tokens": prompt, "output_tokens": output,
            "thoughts_tokens": thoughts, "total_tokens": prompt + output + thoughts}


def test_call_cost_bills_thinking_at_the_output_price():
    price = Price("p", 0.30, 2.50)
    # 1M input at $0.30 + (0.5M output + 0.5M thinking) at $2.50
    assert call_cost_usd(_call(1_000_000, 500_000, 500_000), price) == pytest.approx(2.80)
    assert call_cost_usd(_call(outcome="error"), price) == 0


def test_cost_per_1000_includes_retries_and_converts_to_inr(monkeypatch):
    monkeypatch.setattr(compare_models, "USD_TO_INR", 90.0)
    price = Price("p", 1.0, 10.0)
    runs = [
        {"calls": [_call(1000, 100, 0)]},                          # $0.001 + $0.001 = $0.002
        {"calls": [_call(outcome="error"), _call(1000, 100, 100)]},  # $0.001 + $0.002 = $0.003
    ]
    cost = cost_per_1000(runs, price)
    assert cost["usd"] == pytest.approx(2.5)  # mean $0.0025 x 1000
    assert cost["inr"] == pytest.approx(225.0)
    assert cost_per_1000([], price) is None


def test_every_price_is_positive_and_flash_has_both_periods():
    flash = compare_models.PRICES["gemini-3.8-flash"]
    assert {p.label for p in flash} == {"to 31 Dec 2026", "from 1 Jan 2027"}
    for prices in compare_models.PRICES.values():
        assert all(p.input_usd_per_m > 0 and p.output_usd_per_m > 0 for p in prices)
    assert compare_models.USD_TO_INR > 0


def test_percentile_interpolates():
    assert percentile([], 50) is None
    assert percentile([3.0], 95) == 3.0
    assert percentile([1.0, 2.0, 3.0, 4.0], 50) == 2.5
    assert percentile(list(map(float, range(1, 101))), 95) == pytest.approx(95.05)


def test_prediction_file_name_includes_model_and_commit(tmp_path):
    assert score_labels.predictions_path("gemini-3.8-flash", "abc1234", directory=tmp_path).name == (
        "gemini-3.8-flash__abc1234.json")
    assert score_labels.predictions_path("models/odd name", "abc1234", True, tmp_path).name == (
        "models-odd-name__abc1234-dirty.json")


def test_git_state_keys_on_the_last_prompt_commit():
    commit, dirty = score_labels.git_state()
    expected = score_labels._git("log", "-1", "--format=%h", "HEAD", "--", *score_labels.PROMPT_FILES)
    assert commit == expected and isinstance(dirty, bool)


def test_prompt_fingerprint_is_stable_and_offline():
    first = score_labels.prompt_fingerprint()
    assert first and len(first) == 12
    assert score_labels.prompt_fingerprint() == first


class _FakeIntelligence:
    """Stands in for ``intelligence``: records the model used and meters two attempts."""

    def __init__(self):
        import config

        self.config = config
        self.models = []

    def get_gemini_analysis(self, text, max_retries=None, *, usage=None):
        from llm_usage import OUTCOME_ERROR, OUTCOME_OK, CallRecord

        self.models.append(self.config.AETOS_GEMINI_MODEL)
        usage.record(CallRecord(OUTCOME_ERROR, 0.1))
        usage.record(CallRecord(OUTCOME_OK, 1.5, 100, 20, 30, 150))
        return {"TRL": 4, "trl_applicable": True, "technologies": ["radar"], "guardrail_status": "verified",
                "analysis_model": self.config.AETOS_GEMINI_MODEL}

    @staticmethod
    def analysis_succeeded(result):
        return result.get("guardrail_status") not in ("error", "skipped")


def test_predict_writes_metadata_and_per_call_usage_and_resumes(tmp_path, monkeypatch):
    import sys

    import config

    fake = _FakeIntelligence()
    monkeypatch.setitem(sys.modules, "intelligence", fake)
    monkeypatch.setattr(config, "AETOS_GEMINI_MODEL", "default-model")
    monkeypatch.setattr(score_labels, "git_state", lambda: ("abc1234", False))
    monkeypatch.setattr(score_labels, "prompt_fingerprint", lambda: "fp0123456789")
    monkeypatch.setattr(score_labels, "PREDICTIONS_DIR", tmp_path)
    fixture = tmp_path / "set.json"
    documents = [{"id": "a", "abstract": "x"}, {"id": "b", "abstract": "y"}]
    fixture.write_text(json.dumps({"documents": documents}), encoding="utf-8")
    monkeypatch.setattr(score_labels, "FIXTURE", fixture)
    monkeypatch.setattr(score_labels, "REPO_DIR", tmp_path)
    labels = [{"id": "a"}, {"id": "b"}]

    saved, path = score_labels.predict(labels, 2, model="gemini-3.8-flash")
    assert path == tmp_path / "gemini-3.8-flash__abc1234.json"
    assert fake.models == ["gemini-3.8-flash"] * 4
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    meta = on_disk["meta"]
    assert meta["model"] == "gemini-3.8-flash" and meta["git_commit"] == "abc1234"
    assert meta["prompt_fingerprint"] == "fp0123456789" and meta["runs_requested"] == 2
    assert meta["created_at"] and meta["updated_at"] and meta["fixture"] == "set.json"
    run = on_disk["runs"]["a"][0]
    assert run["status"] == "ok" and run["TRL"] == 4 and run["attempts"] == 2
    assert run["calls"][1] == {"outcome": "ok", "latency_s": 1.5, "prompt_tokens": 100, "output_tokens": 20,
                               "thoughts_tokens": 30, "total_tokens": 150}

    score_labels.predict(labels, 3, model="gemini-3.8-flash", workers=2)  # resumes: one more run each
    assert len(fake.models) == 6
    assert [len(v) for v in json.loads(path.read_text(encoding="utf-8"))["runs"].values()] == [3, 3]
    monkeypatch.setattr(score_labels, "prompt_fingerprint", lambda: "different000")
    with pytest.raises(SystemExit, match="different prompt"):
        score_labels.predict(labels, 4, model="gemini-3.8-flash")


def _write_predictions(directory, model, commit, runs_by_id, fingerprint="fp1"):
    path = directory / f"{model}__{commit}.json"
    path.write_text(json.dumps({
        "meta": {"model": model, "git_commit": commit, "git_dirty": False, "prompt_fingerprint": fingerprint,
                 "created_at": "2026-12-14T00:00:00+00:00", "updated_at": "2026-12-14T01:00:00+00:00"},
        "runs": runs_by_id,
    }), encoding="utf-8")


def _run(trl, latency=1.0, prompt=1000, output=100, thoughts=0, status="ok", applicable=None):
    failed = [_call(outcome="error")] * 3
    calls = [_call(prompt, output, thoughts, latency=latency)] if status == "ok" else failed
    return {"status": status, "TRL": trl if status == "ok" else 0, "trl_applicable": applicable,
            "technologies": ["radar"], "attempts": len(calls), "calls": calls}


def test_comparison_table_from_synthetic_prediction_files(tmp_path, monkeypatch):
    labels = [
        {"id": "a", "applies": True, "trl": 4, "technologies": ["radar"], "confidence": "H", "notes": ""},
        {"id": "b", "applies": True, "trl": 7, "technologies": [], "confidence": "M", "notes": ""},
        {"id": "c", "applies": False, "trl": None, "technologies": [], "confidence": "H", "notes": ""},
    ]
    _write_predictions(tmp_path, "gemini-3.5-flash-lite", "aaa1111", {
        "a": [_run(4, 1.0), _run(4, 2.0)],
        "b": [_run(6, 3.0), _run(0, status="error")],
        "c": [_run(2, 4.0), _run(2, 5.0)],
    })
    _write_predictions(tmp_path, "gemini-3.8-flash", "bbb2222", {
        "a": [_run(5, thoughts=200), _run(5, thoughts=200)],
        "b": [_run(7, thoughts=200), _run(7, thoughts=200)],
        "c": [_run(None, applicable=False), _run(None, applicable=False)],
    }, fingerprint="fp2")
    summaries = compare_models.load_summaries(tmp_path, labels)
    lite, flash = summaries

    assert lite["model"] == "gemini-3.5-flash-lite" and lite["commit"] == "aaa1111"
    assert lite["failure_rate"] == round(1 / 6, 3) and lite["retries_per_run"] == 0.333
    assert lite["latency_p50"] == 3.0
    assert lite["metrics"]["overall"]["exact"] == 0.5  # a right, b 6 vs 7
    assert flash["metrics"]["not_applicable_given_trl"]["correctly_abstained"] == 1
    assert flash["metrics"]["consistency"]["identical_trl"] == 1.0
    assert [p.label for p, _ in flash["costs"]] == ["to 31 Dec 2026", "from 1 Jan 2027"]

    monkeypatch.setattr(compare_models, "PROMPT_LABELS", {"fp2": "v2: rubric + n/a"})
    report = render_comparison(summaries, "Labeller X", 3)
    assert "Labeller X" in report and "evals/LABELLING_GUIDE.md" in report
    assert ("| gemini-3.5-flash-lite | `aaa1111` | `fp1` | 2/2 | 50% | 100% | 50% | -0.50 | 100% / 100% "
            "| 0/1 / 1/1 | 0/2 | 100% |") in report
    assert ("| gemini-3.8-flash | `bbb2222` | v2: rubric + n/a (`fp2`) | 2/2 | 50% | 100% | 100% | +0.50 "
            "| 100% / 100% | 1/1 / 0/1 | 0/2 |") in report
    assert compare_models.PRICE_SOURCE in report and str(compare_models.USD_TO_INR) in report
    assert "from 1 Jan 2027: $" in report and "₹" in report
    assert "python -m evals.compare_models --run" in report
    assert "| c | N/A | 2 (2, 2) | n/a (n/a, n/a) |" in report
    assert "Partial runs" not in report
    assert "Partial runs" in render_comparison(summaries, "Labeller X", 4)
