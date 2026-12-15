"""Command-line batch run: fetch, analyze and store documents for one topic.

Runs without Celery or the API. Uses up to four threads; the Gemini rate
limiter in ``intelligence`` is shared between them.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import logging

import pandas as pd
from tqdm import tqdm

import config
from auth import validate_and_sanitize_topic
from database import save_to_db
from ingest import fetch_arxiv_data
from ingest_patents import fetch_patent_data
from intelligence import analysis_succeeded, get_gemini_analysis
from llm_usage import UsageMeter
from safeguards import RetryBudget

logger = logging.getLogger(__name__)


def analyze_document(row_tuple, budget: RetryBudget | None = None, usage: UsageMeter | None = None):
    """Analyze a single DataFrame row inside a ThreadPoolExecutor."""
    _, row = row_tuple
    try:
        summary = str(row.get("summary") or "")
        if len(summary.split()) < 25:
            skipped = {"guardrail_status": "skipped", "strategic_summary": "Skipped: Abstract too short."}
            return {**row.to_dict(), **skipped}
        insights = get_gemini_analysis(summary, budget=budget, usage=usage)
        merged = row.to_dict()
        if isinstance(insights, dict):
            merged.update(insights)
        return merged
    except Exception as exc:
        logger.warning("Error analyzing document: %s", exc)
        return {**row.to_dict(), "guardrail_status": "error"}


def run_pipeline(topic: str, num_documents: int = 20) -> int:
    """Run one-off local ingestion, safeguarded LLM analysis, and MongoDB persistence."""
    clean_topic, _ = validate_and_sanitize_topic(topic)
    logger.info("Starting AETOS batch run for topic='%s' (num_documents=%s)", clean_topic, num_documents)

    max_per_source = max(1, num_documents // 2)
    arxiv_df = fetch_arxiv_data(clean_topic, max_results=max_per_source)
    patents_df = fetch_patent_data(clean_topic, max_results=max_per_source)

    frames = [df for df in (arxiv_df, patents_df) if isinstance(df, pd.DataFrame) and not df.empty]
    if not frames:
        logger.info("No documents fetched. Exiting.")
        return 0

    combined_df = pd.concat(frames, ignore_index=True, sort=False)
    combined_df["published"] = pd.to_datetime(combined_df["published"], errors="coerce", utc=True)

    min_summary_length = 150
    combined_df = combined_df.dropna(subset=["summary"])
    combined_df = combined_df[combined_df["summary"].astype(str).str.len() >= min_summary_length]

    if combined_df.empty:
        logger.info("No high-quality documents found. Exiting.")
        return 0

    budget = RetryBudget(config.AETOS_JOB_RETRY_BUDGET)
    usage = UsageMeter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
        results_iterator = executor.map(
            lambda row_tuple: analyze_document(row_tuple, budget, usage), combined_df.iterrows()
        )
        all_insights = list(tqdm(results_iterator, total=len(combined_df), desc="Analyzing Documents"))

    logger.info("Model usage: %s", usage.summary())
    # Not-applicable TRLs are None, so success is the guardrail status, not TRL != 0.
    processed_df = pd.DataFrame([doc for doc in all_insights if analysis_succeeded(doc)])

    if processed_df.empty:
        return 0

    return save_to_db(processed_df)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Run AETOS batch intelligence pipeline.")
    parser.add_argument("--topic", default="quantum cryptography", help="Technology topic to analyze.")
    parser.add_argument("--num-documents", type=int, default=10, help="Target document count across sources.")
    args = parser.parse_args()
    saved = run_pipeline(topic=args.topic, num_documents=args.num_documents)
    print(f"AETOS batch run complete. Saved/updated {saved} documents.")
