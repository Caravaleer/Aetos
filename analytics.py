"""Deterministic technology analytics engine for AETOS.

Computes adoption S-curves, NetworkX technology co-occurrence convergence,
and least-squares (numpy) TRL trend forecasts directly from ingested
documents — eliminating LLM hallucination in quantitative charts.
"""

from __future__ import annotations

from itertools import combinations
from typing import Any

import networkx as nx
import numpy as np
import pandas as pd


def _extract_published_value(value: Any) -> Any:
    """Handle ISO strings, datetimes, and serialized MongoDB {'$date': ...} dicts."""
    if isinstance(value, dict) and "$date" in value:
        return value["$date"]
    return value


def _prepare_published_dates(df: pd.DataFrame) -> pd.Series:
    if "published" not in df.columns:
        return pd.Series(dtype="datetime64[ns]", index=df.index)
    raw = df["published"].map(_extract_published_value)
    parsed = pd.to_datetime(raw, errors="coerce", utc=True)
    return parsed


def trl_not_applicable_mask(df: pd.DataFrame) -> pd.Series:
    """True for documents the model judged to have no applicable TRL.

    Only an explicit boolean false counts. Documents stored before
    ``trl_applicable`` existed have no such field (or NaN once in a
    DataFrame) and are treated as applicable.
    """
    if "trl_applicable" not in df.columns:
        return pd.Series(False, index=df.index)
    return df["trl_applicable"].map(lambda value: isinstance(value, (bool, np.bool_)) and not value)


def calculate_s_curve(df: pd.DataFrame) -> list[dict[str, int]]:
    """Calculate yearly and cumulative publication counts (S-curve adoption)."""
    if df is None or df.empty or "published" not in df.columns:
        return []

    work = df.copy()
    work["published_date"] = _prepare_published_dates(work)
    work = work.dropna(subset=["published_date"])
    if work.empty:
        return []

    work["year"] = work["published_date"].dt.year
    yearly_counts = work["year"].value_counts().sort_index()
    cumulative_counts = yearly_counts.cumsum()

    s_curve_data: list[dict[str, int]] = []
    for year, count in yearly_counts.items():
        s_curve_data.append(
            {
                "year": int(year),
                "count": int(count),
                "cumulative_count": int(cumulative_counts.loc[year]),
            }
        )
    return s_curve_data


def find_technology_convergence(df: pd.DataFrame, top_n: int = 10) -> list[dict[str, Any]]:
    """Analyze technology co-occurrence using NetworkX to surface convergence pairs."""
    if df is None or df.empty or "technologies" not in df.columns or top_n <= 0:
        return []

    graph = nx.Graph()

    for tech_list in df["technologies"].dropna():
        if not isinstance(tech_list, (list, tuple, set)):
            continue
        # Deduplicate case-insensitively within a single document to prevent self-loops
        seen: dict[str, str] = {}
        for item in tech_list:
            if not isinstance(item, str):
                continue
            cleaned = " ".join(item.split()).strip()
            if cleaned and cleaned.casefold() not in seen:
                seen[cleaned.casefold()] = cleaned

        unique_techs = sorted(seen.values(), key=str.casefold)
        if len(unique_techs) < 2:
            continue

        for tech1, tech2 in combinations(unique_techs, 2):
            if graph.has_edge(tech1, tech2):
                graph[tech1][tech2]["weight"] += 1
            else:
                graph.add_edge(tech1, tech2, weight=1)

    if not graph.edges(data=True):
        return []

    sorted_edges = sorted(
        graph.edges(data=True),
        key=lambda edge: (-int(edge[2]["weight"]), edge[0].casefold(), edge[1].casefold()),
    )

    return [
        {
            "tech_1": str(edge[0]),
            "tech_2": str(edge[1]),
            "strength": int(edge[2]["weight"]),
        }
        for edge in sorted_edges[:top_n]
    ]


def calculate_trl_progression(df: pd.DataFrame, forecast_years: int = 3) -> dict[str, Any]:
    """Calculate historical yearly average TRL and linear-regression forecast.

    Documents with ``trl_applicable`` false (reviews, surveys, roadmaps, ...)
    have no TRL and are left out, as are documents without a usable TRL or
    publication date. ``scored_documents`` counts the documents that went
    into the means; ``not_applicable_documents`` counts those left out
    because no TRL applies.

    Forecast values are strictly clamped to valid TRL bounds [1.0, 9.0].
    """
    empty: dict[str, Any] = {
        "history": [],
        "forecast": [],
        "scored_documents": 0,
        "not_applicable_documents": 0,
    }
    if df is None or df.empty:
        return empty

    not_applicable = trl_not_applicable_mask(df)
    empty["not_applicable_documents"] = int(not_applicable.sum())
    if "published" not in df.columns or "TRL" not in df.columns:
        return empty

    work = df[~not_applicable].copy()
    work["published_date"] = _prepare_published_dates(work)
    work["TRL_num"] = pd.to_numeric(work["TRL"], errors="coerce")
    work = work.dropna(subset=["published_date", "TRL_num"])
    work = work[(work["TRL_num"] >= 1) & (work["TRL_num"] <= 9)]

    if work.empty:
        return empty

    work["year"] = work["published_date"].dt.year
    yearly_trl = work.groupby("year")["TRL_num"].mean().round(2).sort_index()

    history = [
        {"year": int(year), "avg_trl": float(trl)}
        for year, trl in yearly_trl.items()
    ]

    forecast: list[dict[str, Any]] = []
    if len(yearly_trl) >= 2 and forecast_years > 0:
        # Ordinary least-squares line through (year, mean TRL); identical to
        # scikit-learn's LinearRegression for one feature, without the dependency.
        x_train = yearly_trl.index.to_numpy(dtype=float)
        y_train = yearly_trl.to_numpy(dtype=float)
        slope, intercept = np.polyfit(x_train, y_train, deg=1)

        last_year = int(yearly_trl.index.max())
        future_years = np.arange(last_year + 1, last_year + 1 + forecast_years)
        predicted = np.clip(slope * future_years + intercept, 1.0, 9.0).round(2)

        forecast = [
            {"year": int(year), "avg_trl": float(trl)}
            for year, trl in zip(future_years.flatten(), predicted, strict=True)
        ]

    return {
        "history": history,
        "forecast": forecast,
        "scored_documents": len(work),
        "not_applicable_documents": empty["not_applicable_documents"],
    }
