"""Offline unit tests for deterministic analytics in analytics.py."""

from __future__ import annotations

import json

import pandas as pd

from analytics import (
    calculate_s_curve,
    calculate_trl_progression,
    find_technology_convergence,
)


def test_calculate_s_curve_deterministic_and_non_mutating(sample_documents):
    df = pd.DataFrame(sample_documents)
    original_columns = list(df.columns)

    result = calculate_s_curve(df)

    # Caller DataFrame must not be mutated
    assert list(df.columns) == original_columns
    assert result == [
        {"year": 2021, "count": 1, "cumulative_count": 1},
        {"year": 2022, "count": 1, "cumulative_count": 2},
        {"year": 2024, "count": 1, "cumulative_count": 3},
    ]
    # Native JSON-serializable Python types
    json.dumps(result)


def test_calculate_s_curve_handles_empty_and_invalid_dates():
    assert calculate_s_curve(pd.DataFrame()) == []
    assert calculate_s_curve(pd.DataFrame([{"title": "No date"}])) == []
    assert calculate_s_curve(pd.DataFrame([{"published": "not-a-date"}])) == []


def test_find_technology_convergence_ranks_cooccurrences_and_deduplicates_within_doc():
    df = pd.DataFrame(
        [
            {"technologies": ["QKD", "qkd", "Photonic Repeaters", "Optical Fiber"]},
            {"technologies": ["QKD", "Photonic Repeaters"]},
            {"technologies": ["Optical Fiber", "Lattice Crypto"]},
            {"technologies": None},
        ]
    )

    pairs = find_technology_convergence(df, top_n=5)
    assert pairs[0]["strength"] == 2
    assert {pairs[0]["tech_1"], pairs[0]["tech_2"]} == {"QKD", "Photonic Repeaters"}
    # No self-loops even when QKD appeared twice with different casing
    assert all(p["tech_1"].casefold() != p["tech_2"].casefold() for p in pairs)
    json.dumps(pairs)


def test_calculate_trl_progression_forecasts_and_clamps_bounds():
    # Steep upward trend should clamp upper forecast at 9.0
    rising_df = pd.DataFrame(
        [
            {"published": "2020-01-01", "TRL": 4},
            {"published": "2021-06-15", "TRL": 7},
            {"published": "2022-09-01", "TRL": 9},
        ]
    )
    rising = calculate_trl_progression(rising_df)
    assert len(rising["history"]) == 3
    assert len(rising["forecast"]) == 3
    assert all(1.0 <= pt["avg_trl"] <= 9.0 for pt in rising["forecast"])
    assert rising["forecast"][-1]["avg_trl"] == 9.0

    # Steep downward trend should clamp lower forecast at 1.0
    falling_df = pd.DataFrame(
        [
            {"published": "2020-01-01", "TRL": 6},
            {"published": "2021-01-01", "TRL": 2},
        ]
    )
    falling = calculate_trl_progression(falling_df)
    assert all(1.0 <= pt["avg_trl"] <= 9.0 for pt in falling["forecast"])
    assert falling["forecast"][-1]["avg_trl"] == 1.0
    json.dumps(rising)
    json.dumps(falling)


def test_calculate_trl_progression_single_year_returns_history_without_forecast():
    df = pd.DataFrame(
        [
            {"published": "2024-01-10", "TRL": 4},
            {"published": "2024-06-10", "TRL": 6},
        ]
    )
    res = calculate_trl_progression(df)
    assert res["history"] == [{"year": 2024, "avg_trl": 5.0}]
    assert res["forecast"] == []


def test_calculate_trl_progression_ignores_documents_without_an_applicable_trl():
    df = pd.DataFrame(
        [
            {"published": "2020-01-01", "TRL": 2, "trl_applicable": True},
            {"published": "2020-06-01", "TRL": None, "trl_applicable": False,
             "trl_not_applicable_reason": "literature review"},
            # A stray integer on a not-applicable record must not leak into the mean.
            {"published": "2021-03-01", "TRL": 8, "trl_applicable": False,
             "trl_not_applicable_reason": "survey"},
            {"published": "2021-06-01", "TRL": 4, "trl_applicable": True},
        ]
    )
    res = calculate_trl_progression(df)
    assert res["history"] == [{"year": 2020, "avg_trl": 2.0}, {"year": 2021, "avg_trl": 4.0}]
    assert res["scored_documents"] == 2
    assert res["not_applicable_documents"] == 2
    json.dumps(res)


def test_calculate_trl_progression_treats_legacy_documents_as_applicable():
    # Documents stored before trl_applicable existed have no such field; mixed with new
    # documents the column holds NaN for them.
    legacy_only = pd.DataFrame([{"published": "2022-01-01", "TRL": 5}])
    assert calculate_trl_progression(legacy_only)["scored_documents"] == 1

    mixed = pd.DataFrame(
        [
            {"published": "2022-01-01", "TRL": 5},
            {"published": "2022-05-01", "TRL": None, "trl_applicable": False,
             "trl_not_applicable_reason": "roadmap"},
        ]
    )
    res = calculate_trl_progression(mixed)
    assert res["history"] == [{"year": 2022, "avg_trl": 5.0}]
    assert res["scored_documents"] == 1 and res["not_applicable_documents"] == 1


def test_calculate_trl_progression_with_only_not_applicable_documents_is_empty():
    df = pd.DataFrame(
        [{"published": "2023-01-01", "TRL": None, "trl_applicable": False,
          "trl_not_applicable_reason": "position paper"}]
    )
    assert calculate_trl_progression(df) == {
        "history": [],
        "forecast": [],
        "scored_documents": 0,
        "not_applicable_documents": 1,
    }
