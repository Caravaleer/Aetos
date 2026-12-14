"""arXiv ingestion: candidate pool sizing, relevance filtering, and source budgeting."""

from __future__ import annotations

from typing import Any

import pandas as pd

import config
import ingest
import worker


def _feed(entries: list[tuple[str, str]]) -> bytes:
    items = "".join(
        f"""<entry>
  <id>http://arxiv.org/abs/{i}</id>
  <title>{title}</title>
  <summary>{summary}</summary>
  <published>2026-01-0{(i % 9) + 1}T00:00:00Z</published>
  <author><name>A. Author</name></author>
</entry>"""
        for i, (title, summary) in enumerate(entries)
    )
    return f'<feed xmlns="http://www.w3.org/2005/Atom">{items}</feed>'.encode()


class _Response:
    def __init__(self, content: bytes) -> None:
        self.content = content

    def raise_for_status(self) -> None:
        return None


def _install_feed(monkeypatch, entries: list[tuple[str, str]], seen: dict[str, Any]) -> None:
    def fake_get(url: str, params: dict[str, Any], timeout: int) -> _Response:
        seen.update(params)
        return _Response(_feed(entries))

    monkeypatch.setattr(ingest.requests, "get", fake_get)


def test_fetches_a_larger_candidate_pool_then_trims_to_request(monkeypatch) -> None:
    seen: dict[str, Any] = {}
    # The newest hits don't mention the topic (arXiv `all:` also matches categories).
    entries = [("Unrelated optics note", "Nothing about the topic here.")] * 4
    entries += [(f"Photonics result {i}", "A photonics study.") for i in range(6)]
    _install_feed(monkeypatch, entries, seen)

    df = ingest.fetch_arxiv_data("photonics", max_results=3)

    assert seen["max_results"] == ingest.MIN_CANDIDATES  # 3 * 3 < 20, so the floor applies
    assert seen["sortBy"] == "relevance"  # spread across years for the time-series analytics
    assert len(df) == 3
    assert df["title"].str.contains("Photonics").all()


def test_candidate_pool_scales_with_request_and_is_capped() -> None:
    def pool(n: int) -> int:
        return min(ingest.MAX_CANDIDATES, max(ingest.MIN_CANDIDATES, n * ingest.CANDIDATE_MULTIPLIER))

    assert pool(1) == 20
    assert pool(10) == 30
    assert pool(50) == 100


def test_relevance_check_matches_singular_forms(monkeypatch) -> None:
    _install_feed(monkeypatch, [("Integrated photonic chips", "A photonic waveguide design.")], {})
    assert len(ingest.fetch_arxiv_data("photonics", max_results=1)) == 1


def test_arxiv_gets_the_whole_budget_when_patents_are_disabled(monkeypatch) -> None:
    requested: dict[str, int] = {}

    def fake_arxiv(topic: str, max_results: int) -> pd.DataFrame:
        requested["arxiv"] = max_results
        return pd.DataFrame()

    def fake_patents(topic: str, max_results: int) -> pd.DataFrame:
        requested["patents"] = max_results
        return pd.DataFrame()

    monkeypatch.setattr(worker, "fetch_arxiv_data", fake_arxiv)
    monkeypatch.setattr(worker, "fetch_patent_data", fake_patents)

    monkeypatch.setattr(config, "AETOS_ENABLE_PATENTS", False)
    worker.execute_analysis_pipeline("photonics", num_documents=6)
    assert requested["arxiv"] == 6

    monkeypatch.setattr(config, "AETOS_ENABLE_PATENTS", True)
    worker.execute_analysis_pipeline("photonics", num_documents=6)
    assert requested == {"arxiv": 3, "patents": 3}


def test_multi_word_topics_require_every_word(monkeypatch) -> None:
    seen: dict[str, Any] = {}
    entries = [
        ("Introduction to Solid State Physics", "Band theory of crystalline solids."),  # no battery
        ("SoLid detector calibration", "A neutrino experiment called SoLid."),  # no state or battery
        ("Advancements in solid-state sodium batteries", "Solid electrolytes for sodium battery cells."),
    ]
    _install_feed(monkeypatch, entries, seen)

    df = ingest.fetch_arxiv_data("solid state batteries", max_results=5)

    assert seen["search_query"] == "(all:solid) AND (all:state) AND (all:batteries OR all:battery)"
    assert df["title"].tolist() == ["Advancements in solid-state sodium batteries"]


def test_topic_words_match_at_word_starts_only() -> None:
    terms = ingest._topic_terms("state")
    assert ingest._mentions_every_term("A state-space model", terms)
    assert not ingest._mentions_every_term("Real estate prices", terms)
