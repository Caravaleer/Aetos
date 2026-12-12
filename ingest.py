"""arXiv ingestion connector for AETOS."""

from __future__ import annotations

import logging

import pandas as pd
import requests
from defusedxml import ElementTree as ET

import config

logger = logging.getLogger(__name__)


CANDIDATE_MULTIPLIER = 3
MIN_CANDIDATES = 20
MAX_CANDIDATES = 100


def _keyword_forms(topic: str) -> set[str]:
    """Topic words plus simple singular forms, so 'photonics' also matches 'photonic'."""
    forms: set[str] = set()
    for word in topic.lower().split():
        forms.add(word)
        if len(word) > 4 and word.endswith("s"):
            forms.add(word[:-1])
    return forms


def fetch_arxiv_data(topic: str, max_results: int = 10) -> pd.DataFrame:
    """Fetch up to ``max_results`` recent arXiv papers relevant to ``topic``.

    arXiv's ``all:`` search also matches categories and comments, so some hits
    never mention the topic. Fetch a larger candidate pool, filter, then trim,
    so the relevance check doesn't shrink the batch below what was asked for.
    """
    candidates = min(MAX_CANDIDATES, max(MIN_CANDIDATES, max_results * CANDIDATE_MULTIPLIER))
    params = {
        "search_query": f"all:{topic}",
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

        topic_keywords = _keyword_forms(topic)
        relevant_papers = [
            paper
            for paper in all_papers
            if any(
                keyword in (paper["title"] + " " + paper["summary"]).lower()
                for keyword in topic_keywords
            )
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
