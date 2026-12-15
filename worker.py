"""Celery task, job dispatch and job status lookup for AETOS.

``POST /api/analyze/<topic>`` enqueues ``run_analysis_pipeline_task`` on Redis
and returns 202. With ``SYNC_FALLBACK=true`` the pipeline instead runs inside
the request and the job record lives in a bounded in-process registry; that
mode is for single-process development and does not work across multiple
gunicorn workers.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import pandas as pd

try:  # Celery is optional: the Vercel deployment runs jobs inline (SYNC_FALLBACK).
    from celery import Celery
    from celery.result import AsyncResult
except ImportError:  # pragma: no cover - exercised only where Celery isn't installed
    Celery = None
    AsyncResult = None

import config
from database import record_topic, save_to_db
from ingest import fetch_arxiv_data
from ingest_patents import fetch_patent_data
from intelligence import analysis_succeeded, get_gemini_analysis
from llm_usage import UsageMeter
from safeguards import RetryBudget

logger = logging.getLogger(__name__)

celery_app = None
if Celery is not None:
    celery_app = Celery(
        "aetos_tasks",
        broker=os.getenv("CELERY_BROKER_URL", config.CELERY_BROKER_URL),
        backend=os.getenv("CELERY_RESULT_BACKEND", config.CELERY_RESULT_BACKEND),
    )
    celery_app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        timezone="UTC",
        enable_utc=True,
        task_track_started=True,
        broker_connection_retry_on_startup=False,
    )

# Bounded registry of SYNC_FALLBACK jobs so GET /api/jobs/<id> can report them.
_LOCAL_JOBS_MAX = 256
_LOCAL_JOBS: OrderedDict[str, dict[str, Any]] = OrderedDict()
_LOCAL_JOBS_LOCK = threading.Lock()


def _record_local_job(job_id: str, payload: dict[str, Any]) -> None:
    with _LOCAL_JOBS_LOCK:
        _LOCAL_JOBS[job_id] = payload
        _LOCAL_JOBS.move_to_end(job_id)
        while len(_LOCAL_JOBS) > _LOCAL_JOBS_MAX:
            _LOCAL_JOBS.popitem(last=False)


def get_local_job(job_id: str) -> dict[str, Any] | None:
    with _LOCAL_JOBS_LOCK:
        job = _LOCAL_JOBS.get(job_id)
        return dict(job) if job is not None else None


def is_broker_available(timeout: float = 0.5) -> bool:
    """Quickly verify whether the configured Redis/Celery broker TCP socket is reachable."""
    if celery_app is None:
        return False
    broker_url = os.getenv("CELERY_BROKER_URL", config.CELERY_BROKER_URL)
    if not broker_url:
        return False

    parsed = urlparse(broker_url)
    host = parsed.hostname or "localhost"
    port = parsed.port or 6379
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def execute_analysis_pipeline(
    topic: str,
    num_documents: int = 20,
    *,
    progress_callback: Any | None = None,
    db: Any | None = None,
    retry_budget: int | None = None,
) -> dict[str, Any]:
    """Fetch sources, run guarded Gemini extraction per document, upsert results.

    Request pacing is handled by the shared rate limiter in ``intelligence``;
    ``retry_budget`` caps retries across all documents in this run. The result's
    ``llm_usage`` aggregates every model call the job made (calls, tokens, and
    summed request latency), including retries and rejected responses.
    """
    started_at = datetime.now(timezone.utc).isoformat()
    usage = UsageMeter()
    logger.info("Starting AETOS intelligence run for topic='%s' (num_documents=%s)", topic, num_documents)

    # Split the budget between sources only when both are active; with patents
    # disabled (e.g. on Vercel) arXiv gets the whole budget.
    max_per_source = max(1, num_documents // 2) if config.AETOS_ENABLE_PATENTS else num_documents
    arxiv_df = fetch_arxiv_data(topic, max_results=max_per_source)
    patents_df = fetch_patent_data(topic, max_results=max_per_source)

    frames = [df for df in (arxiv_df, patents_df) if isinstance(df, pd.DataFrame) and not df.empty]
    if not frames:
        return {
            "topic": topic,
            "fetched": 0,
            "candidates": 0,
            "analyzed": 0,
            "saved": 0,
            "avg_grounding_score": 0.0,
            "llm_usage": usage.summary(),
            "started_at": started_at,
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "message": "Analysis complete. No documents fetched from sources.",
        }

    combined_df = pd.concat(frames, ignore_index=True, sort=False)
    combined_df["published"] = pd.to_datetime(combined_df["published"], errors="coerce", utc=True)

    min_summary_length = 150
    fetched_count = len(combined_df)
    combined_df = combined_df.dropna(subset=["summary"])
    combined_df = combined_df[combined_df["summary"].astype(str).str.len() >= min_summary_length]
    candidate_count = len(combined_df)

    if combined_df.empty:
        return {
            "topic": topic,
            "fetched": fetched_count,
            "candidates": 0,
            "analyzed": 0,
            "saved": 0,
            "avg_grounding_score": 0.0,
            "llm_usage": usage.summary(),
            "started_at": started_at,
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "message": "Analysis complete. No high-quality candidate documents found.",
        }

    budget = RetryBudget(
        retry_budget if retry_budget is not None else config.AETOS_JOB_RETRY_BUDGET
    )

    all_insights: list[dict[str, Any]] = []
    grounding_scores: list[float] = []
    trl_not_applicable = 0
    failed = 0
    last_error: str | None = None

    for idx, (_, row) in enumerate(combined_df.iterrows(), start=1):
        summary = str(row.get("summary") or "")
        if len(summary.split()) < 25:
            continue

        if progress_callback is not None:
            progress_callback(
                {
                    "current": idx,
                    "total": candidate_count,
                    "topic": topic,
                    "stage": "analyzing",
                }
            )

        insights = get_gemini_analysis(summary, budget=budget, usage=usage)
        # A review paper is a successful analysis with TRL None, so success is
        # decided by the guardrail status, not by the TRL value.
        if analysis_succeeded(insights):
            merged = row.to_dict()
            merged.update(insights)
            all_insights.append(merged)
            if insights.get("trl_applicable") is False:
                trl_not_applicable += 1
            if isinstance(insights.get("grounding_score"), (int, float)):
                grounding_scores.append(float(insights["grounding_score"]))
        elif isinstance(insights, dict) and insights.get("guardrail_status") == "error":
            failed += 1
            last_error = str(insights.get("error") or "unknown error")

    saved_count = 0
    if all_insights:
        processed_df = pd.DataFrame(all_insights)
        if not processed_df.empty:
            saved_count = save_to_db(processed_df, db=db, topic=topic)
        record_topic(topic, db=db)

    avg_grounding = round(sum(grounding_scores) / len(grounding_scores), 4) if grounding_scores else 0.0
    llm_usage = usage.summary()
    logger.info(
        "Job usage for '%s': %s calls, %s tokens, %.1f s model latency",
        topic, llm_usage["calls"], llm_usage["total_tokens"], llm_usage["llm_latency_s"],
    )
    return {
        "topic": topic,
        "fetched": fetched_count,
        "candidates": candidate_count,
        "analyzed": len(all_insights),
        # Analyzed papers split by whether a TRL applies (reviews, surveys... get none).
        "trl_scored": len(all_insights) - trl_not_applicable,
        "trl_not_applicable": trl_not_applicable,
        "failed": failed,
        "last_error": last_error,
        "saved": saved_count,
        "avg_grounding_score": avg_grounding,
        "retries_remaining": budget.remaining,
        "llm_usage": llm_usage,
        "started_at": started_at,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "message": f"Analysis complete. Saved {saved_count} documents.",
    }


def _celery_task(fn):
    """Register ``fn`` as a Celery task when Celery is installed; otherwise leave it plain."""
    if celery_app is None:
        return fn
    return celery_app.task(bind=True, name="worker.run_analysis_pipeline_task")(fn)


@_celery_task
def run_analysis_pipeline_task(self: Any, topic: str, num_documents: int = 20) -> dict[str, Any]:
    """Celery task wrapper for asynchronous topic intelligence runs."""

    def _update_progress(meta: dict[str, Any]) -> None:
        try:
            if getattr(self, "request", None) and getattr(self.request, "id", None):
                self.update_state(state="PROGRESS", meta=meta)
        except Exception as exc:  # progress reporting must never fail the job
            logger.debug("Could not publish job progress: %s", exc)

    return execute_analysis_pipeline(
        topic=topic,
        num_documents=num_documents,
        progress_callback=_update_progress,
    )


class QueueUnavailableError(RuntimeError):
    """Raised when a job cannot be enqueued because the broker is unreachable."""


def dispatch_analysis_job(
    topic: str,
    num_documents: int = 20,
    *,
    sync: bool = False,
    db: Any | None = None,
) -> dict[str, Any]:
    """Enqueue an analysis job on Celery, or run it inline when ``sync`` is true.

    Raises ``QueueUnavailableError`` when async dispatch is requested but the
    broker cannot be reached; the API maps that to 503 instead of silently
    running a multi-minute job inside the HTTP request.
    """
    if not sync:
        if not is_broker_available():
            raise QueueUnavailableError("Job queue (Redis) is unreachable.")
        try:
            async_result = run_analysis_pipeline_task.delay(topic, num_documents=num_documents)
        except Exception as exc:
            raise QueueUnavailableError(f"Failed to enqueue job: {exc}") from exc
        return {"mode": "async", "status": "queued", "job_id": str(async_result.id), "topic": topic}

    job_id = f"sync_{uuid.uuid4().hex[:16]}"
    started_at = datetime.now(timezone.utc).isoformat()
    base = {"job_id": job_id, "mode": "sync", "topic": topic, "started_at": started_at}
    _record_local_job(job_id, {**base, "state": "STARTED", "result": None, "error": None})
    try:
        result = execute_analysis_pipeline(topic, num_documents=num_documents, db=db)
    except Exception as exc:
        _record_local_job(
            job_id,
            {
                **base,
                "state": "FAILURE",
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "result": None,
                "error": str(exc),
            },
        )
        raise
    _record_local_job(
        job_id,
        {
            **base,
            "state": "SUCCESS",
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "result": result,
            "error": None,
        },
    )
    return {"mode": "sync", "status": "completed", "job_id": job_id, "topic": topic, "result": result}


def get_job_status(job_id: str) -> dict[str, Any]:
    """Return job state from the local SYNC_FALLBACK registry or Celery.

    Celery reports unknown task IDs as ``PENDING``; there is no way to tell an
    unknown ID from a queued one without a separate job store.
    """
    local = get_local_job(job_id)
    if local is not None:
        return local

    if not is_broker_available():
        raise QueueUnavailableError("Job backend (Redis) is unreachable.")

    async_res = AsyncResult(job_id, app=celery_app)
    state = str(async_res.state)
    payload: dict[str, Any] = {
        "job_id": job_id,
        "state": state,
        "mode": "async",
        "result": None,
        "progress": None,
        "error": None,
    }
    if state == "SUCCESS":
        payload["result"] = async_res.result
    elif state == "PROGRESS":
        payload["progress"] = async_res.info if isinstance(async_res.info, dict) else None
    elif state == "FAILURE":
        payload["error"] = str(async_res.info)
    return payload
