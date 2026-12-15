"""Metric computation for the offline evaluation harness (no model calls)."""

from __future__ import annotations

import json
from functools import partial

import pytest
from test_llm_structured_output import ABSTRACT, VALID_PAYLOAD, FakeClient

import intelligence
from evals.run_eval import FIXTURE_PATH, compute_metrics, evaluate_document, percentile, render_report


def _call(outcome, latency, tokens=0):
    return {"outcome": outcome, "latency_s": latency, "prompt_tokens": tokens, "output_tokens": 0,
            "thoughts_tokens": 0, "total_tokens": tokens}


def _record(status, trl, score, calls, kept=0, stripped=0, rel_kept=0, rel_stripped=0):
    return {
        "id": "https://arxiv.org/abs/x", "topic": "t", "status": status, "error": None, "TRL": trl,
        "grounding_score": score, "guardrail_status": "verified" if score and score >= 0.75 else "partial",
        "entities_kept": kept, "entities_stripped": stripped, "stripped_entities": ["X"] * stripped,
        "relationships_kept": rel_kept, "relationships_stripped": rel_stripped, "wall_time_s": 0.0,
        "calls": calls,
    }


def test_percentile_matches_linear_interpolation():
    assert percentile([], 50) == 0.0
    assert percentile([4.0], 95) == 4.0
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile(list(range(1, 21)), 95) == pytest.approx(19.05)


def test_compute_metrics_aggregates_validity_retries_grounding_and_tokens():
    records = [
        _record("ok", 4, 1.0, [_call("ok", 1.0, 500)], kept=4, stripped=0, rel_kept=2),
        _record("ok", 6, 0.5, [_call("invalid", 2.0, 400), _call("ok", 3.0, 600)], kept=2, stripped=2,
                rel_stripped=1),
        _record("error", None, 0.0, [_call("error", 4.0), _call("error", 5.0), _call("invalid", 6.0, 300)]),
        _record("skipped", None, 0.0, []),
    ]
    m = compute_metrics(records)
    assert m["documents"] == 4
    assert m["status_counts"] == {"error": 1, "ok": 2, "skipped": 1}
    assert m["calls"] == 6 and m["api_errors"] == 2 and m["responses"] == 4
    assert m["schema_valid_responses"] == 2 and m["schema_valid_rate"] == 0.5
    assert m["first_attempt_valid_rate"] == pytest.approx(1 / 3, abs=1e-4)
    assert m["retries"] == 3 and m["documents_retried"] == 2
    assert m["grounding"]["min"] == 0.5 and m["grounding"]["mean"] == 0.75
    assert m["entities"] == {"kept": 6, "stripped": 2, "stripped_share": 0.25}
    assert m["relationships"] == {"kept": 2, "stripped": 1, "stripped_share": pytest.approx(0.3333)}
    assert m["trl_distribution"][4] == 1 and m["trl_distribution"][6] == 1 and m["trl_distribution"][9] == 0
    assert m["latency_s"]["p50"] == 3.5 and m["latency_s"]["max"] == 6.0
    assert m["tokens"]["total"] == 1800 and m["tokens"]["mean_per_document"] == 600.0


def test_evaluate_document_runs_the_production_path_with_a_fake_client():
    client = FakeClient(["not json", json.dumps(VALID_PAYLOAD)])
    analyze = partial(intelligence.get_gemini_analysis, client=client, base_delay=0, sleep_fn=lambda _: None)
    record = evaluate_document({"id": "https://arxiv.org/abs/1", "topic": "t", "abstract": ABSTRACT}, analyze)
    assert record["status"] == "ok" and record["TRL"] == 4
    assert [c["outcome"] for c in record["calls"]] == ["invalid", "ok"]
    assert "Warp Drive" in record["stripped_entities"]

    metrics = compute_metrics([record])
    report = render_report(
        metrics,
        {"run_at": "2026-01-01T00:00:00+00:00", "model": "m", "sdk_version": "1.0", "fixture": "f.json",
         "fixture_fetched_at": "2026-01-01", "topics": ["t"], "results_file": "r.json"},
        [record],
    )
    assert "| Schema-valid responses | 1 / 2 (50.0%) |" in report
    assert "Warp Drive (1)" in report


def test_committed_fixture_has_real_arxiv_abstracts():
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    docs = fixture["documents"]
    assert len(docs) >= 20
    assert len({d["id"] for d in docs}) == len(docs)
    assert all(d["url"].startswith("http://arxiv.org/abs/") for d in docs)
    assert all(len(d["abstract"].split()) >= 25 for d in docs)


def test_metrics_and_report_count_not_applicable_trls_separately():
    review = dict(_record("ok", None, 0.9, [_call("ok", 1.0, 100)]), trl_applicable=False,
                  trl_not_applicable_reason="literature review")
    legacy = _record("ok", 5, 1.0, [_call("ok", 1.0, 100)])  # old results.json: no trl_applicable key
    m = compute_metrics([review, legacy])
    assert m["status_counts"] == {"ok": 2}
    assert m["trl_distribution"][5] == 1 and sum(m["trl_distribution"].values()) == 1
    assert m["trl_not_applicable"] == 1
    assert m["trl_not_applicable_reasons"] == {"literature review": 1}

    report = render_report(
        m,
        {"run_at": "2026-01-01T00:00:00+00:00", "model": "m", "sdk_version": "1.0", "fixture": "f.json",
         "fixture_fetched_at": "2026-01-01", "topics": ["t"], "results_file": "r.json"},
        [review, legacy],
    )
    assert "| Documents | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 1 |" in report
    assert "| ok | n/a (literature review) |" in report


def test_evaluate_document_counts_a_not_applicable_analysis_as_ok():
    from test_llm_structured_output import NOT_APPLICABLE_PAYLOAD, REVIEW_ABSTRACT

    client = FakeClient([json.dumps(NOT_APPLICABLE_PAYLOAD)])
    analyze = partial(intelligence.get_gemini_analysis, client=client)
    doc = {"id": "https://arxiv.org/abs/2", "topic": "t", "abstract": REVIEW_ABSTRACT}
    record = evaluate_document(doc, analyze)
    assert record["status"] == "ok"
    assert record["TRL"] is None and record["trl_applicable"] is False
    assert record["trl_not_applicable_reason"] == "literature review"
