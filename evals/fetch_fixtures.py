"""Fetch the evaluation fixture: real arXiv abstracts for a few topics.

Run once; the output is committed so evaluations are repeatable offline:

    python -m evals.fetch_fixtures

Uses the same ``ingest.fetch_arxiv_data`` as the pipeline, so the abstracts
have the shape and relevance filtering that production runs see.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from ingest import fetch_arxiv_data

TOPICS = (
    "quantum key distribution",
    "solid state batteries",
    "integrated photonics",
    "perovskite solar cells",
)
FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "arxiv_abstracts.json"


def fetch(per_topic: int) -> list[dict[str, str]]:
    seen: set[str] = set()
    items: list[dict[str, str]] = []
    for index, topic in enumerate(TOPICS):
        if index:
            time.sleep(3)  # arXiv asks API clients to wait 3 s between requests
        frame = fetch_arxiv_data(topic, max_results=per_topic)
        for row in frame.to_dict("records"):
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            items.append(
                {
                    "id": row["id"],
                    "url": row["source_url"],
                    "title": row["title"],
                    "abstract": row["summary"],
                    "published": row["published"],
                    "topic": topic,
                }
            )
    return items


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--per-topic", type=int, default=5)
    args = parser.parse_args()
    items = fetch(args.per_topic)
    payload = {
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "arXiv API via ingest.fetch_arxiv_data (sortBy=relevance)",
        "topics": list(TOPICS),
        "documents": items,
    }
    FIXTURE_PATH.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {len(items)} abstracts to {FIXTURE_PATH}")


if __name__ == "__main__":
    main()
