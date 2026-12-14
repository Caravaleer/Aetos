"""Build the fixture for the hand-labelled evaluation: 40 real arXiv abstracts.

Reuses the 20 abstracts of the reliability evaluation (``fixtures/arxiv_abstracts.json``)
and adds 5 abstracts for each topic in ``NEW_TOPICS`` through the same
``ingest.fetch_arxiv_data`` the pipeline uses. Run once; the output is committed:

    python -m evals.build_labelled_set
    python -m evals.make_labelling_sheet
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from ingest import fetch_arxiv_data

EVAL_DIR = Path(__file__).resolve().parent
BASE_FIXTURE = EVAL_DIR / "fixtures" / "arxiv_abstracts.json"
LABELLED_FIXTURE = EVAL_DIR / "fixtures" / "labelled_set.json"
NEW_TOPICS = (
    "intelligent tutoring systems",
    "recommender systems",
    "speech recognition",
    "drones",
)


def build(per_topic: int) -> dict:
    base = json.loads(BASE_FIXTURE.read_text(encoding="utf-8"))
    documents = list(base["documents"])
    seen = {doc["id"] for doc in documents}
    for index, topic in enumerate(NEW_TOPICS):
        if index:
            time.sleep(3)  # arXiv asks API clients to wait 3 s between requests
        added = 0
        for row in fetch_arxiv_data(topic, max_results=per_topic * 2).to_dict("records"):
            if row["id"] in seen or added == per_topic:
                continue
            seen.add(row["id"])
            added += 1
            documents.append(
                {
                    "id": row["id"],
                    "url": row["source_url"],
                    "title": row["title"],
                    "abstract": row["summary"],
                    "published": row["published"],
                    "topic": topic,
                }
            )
        print(f"{topic}: {added} abstracts")
    return {
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "arXiv API via ingest.fetch_arxiv_data (sorted by relevance)",
        "base_fixture": BASE_FIXTURE.relative_to(EVAL_DIR.parent).as_posix(),
        "topics": list(base.get("topics", [])) + list(NEW_TOPICS),
        "documents": documents,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--per-topic", type=int, default=5)
    args = parser.parse_args()
    payload = build(args.per_topic)
    LABELLED_FIXTURE.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {len(payload['documents'])} abstracts to {LABELLED_FIXTURE}")


if __name__ == "__main__":
    main()
