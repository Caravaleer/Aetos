"""arXiv ingestion connector for AETOS."""

from __future__ import annotations

import logging
import re

import pandas as pd
import requests
from defusedxml import ElementTree as ET

import config

logger = logging.getLogger(__name__)


CANDIDATE_MULTIPLIER = 3
MIN_CANDIDATES = 20
MAX_CANDIDATES = 100


def _word_forms(word: str) -> set[str]:
    """A topic word plus simple singular forms ("batteries" -> "battery", "photonics" -> "photonic")."""
    forms = {word}
    if len(word) > 4 and word.endswith("ies"):
        forms.add(word[:-3] + "y")
    elif len(word) > 4 and word.endswith("s"):
        forms.add(word[:-1])
    return forms


def _topic_terms(topic: str) -> list[set[str]]:
    """One set of accepted forms per topic word; every word must be present."""
    return [_word_forms(word) for word in topic.lower().split()]


def _arxiv_query(terms: list[set[str]]) -> str:
    """AND the topic words together (any form of each), e.g.
    (all:solid) AND (all:state) AND (all:batteries OR all:battery)."""
    return " AND ".join("(" + " OR ".join(f"all:{form}" for form in sorted(forms)) + ")" for forms in terms)


def _mentions_every_term(text: str, terms: list[set[str]]) -> bool:
    """Each topic word must start a word in the text, so "solid" matches "solid-state"
    but "state" does not match "estate"."""
    lowered = text.lower()
    return all(any(re.search(rf"\b{re.escape(form)}", lowered) for form in forms) for forms in terms)


def fetch_arxiv_data(topic: str, max_results: int = 10) -> pd.DataFrame:
    """Fetch up to ``max_results`` recent arXiv papers relevant to ``topic``.

    arXiv's ``all:`` search also matches categories and comments, so some hits
    never mention the topic. Fetch a larger candidate pool, filter, then trim,
    so the relevance check doesn't shrink the batch below what was asked for.
    """
    candidates = min(MAX_CANDIDATES, max(MIN_CANDIDATES, max_results * CANDIDATE_MULTIPLIER))
    terms = _topic_terms(topic)
    params = {
        "search_query": _arxiv_query(terms),
        "start": 0,
        "max_results": candidates,
        # Relevance across all years, not newest-first: the S-curve and TRL trend
        # analyse change over time, which a batch of last month's papers can't show.
        "sortBy": "relevance",
        "sortOrder": "descending",
    }

    try:
        logger.info("Fetching %s arXiv candidates for '%s' (want %s)...", candidates, topic, max_results)
        response = requests.get(config.ARXIV_API_URL, params=params, timeout=30)
        response.raise_for_status()

        root = ET.fromstring(response.content)
        ns = {"atom": "http://www.w3.org/2005/Atom"}

        all_papers = []
        for entry in root.findall("atom:entry", ns):
            id_el = entry.find("atom:id", ns)
            title_el = entry.find("atom:title", ns)
            summary_el = entry.find("atom:summary", ns)
            published_el = entry.find("atom:published", ns)
            if not all(el is not None and el.text for el in (id_el, title_el, summary_el, published_el)):
                continue

            authors = [
                name_el.text.strip()
                for author_el in entry.findall("atom:author", ns)
                if (name_el := author_el.find("atom:name", ns)) is not None and name_el.text
            ]

            paper_data = {
                "id": id_el.text.strip(),
                "source_url": id_el.text.strip(),
                "title": " ".join(title_el.text.split()),
                "summary": " ".join(summary_el.text.split()),
                "published": published_el.text.strip()[:10],
                "authors": authors,
                "source": "arxiv",
                "provider_company": "N/A",
            }
            if paper_data["id"] and paper_data["title"] and paper_data["summary"]:
                all_papers.append(paper_data)

        relevant_papers = [
            paper
            for paper in all_papers
            if _mentions_every_term(paper["title"] + " " + paper["summary"], terms)
        ]

        logger.info(
            "Found %s total arXiv papers; %s passed relevance check.",
            len(all_papers),
            len(relevant_papers),
        )
        return pd.DataFrame(relevant_papers[:max_results])

    except Exception as exc:
        logger.error("Error in fetch_arxiv_data: %s", exc)
        return pd.DataFrame()
