"""MongoDB persistence layer for AETOS with deterministic idempotent upserts.

Every ingested document receives a canonical SHA-256 ``doc_id`` derived from
its normalized source and identifier/title so repeated pipeline runs update
existing records cleanly without creating duplicates. All timestamps are stored
as timezone-aware UTC datetimes.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
from datetime import datetime, timezone
from typing import Any

import pandas as pd
from dotenv import load_dotenv
from pymongo import ASCENDING, MongoClient

import config

load_dotenv()

logger = logging.getLogger(__name__)


def _normalize_text(value: Any) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    return re.sub(r"\s+", " ", str(value)).strip().casefold()


def _canonicalize_url(raw: str) -> str:
    cleaned = raw.strip().rstrip("/")
    # Normalize arXiv http/https and version suffixes (e.g. v1, v2) for stable identity
    cleaned = re.sub(r"^https?://", "https://", cleaned, flags=re.IGNORECASE)
    if "arxiv.org/abs/" in cleaned.lower():
        cleaned = re.sub(r"v\d+$", "", cleaned, flags=re.IGNORECASE)
    return cleaned.casefold()


def generate_document_id(record: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hex document ID for idempotent upserts."""
    source = _normalize_text(record.get("source") or "unknown")
    raw_identifier = record.get("source_url") or record.get("id") or ""

    if isinstance(raw_identifier, str) and raw_identifier.strip():
        canonical_key = f"{source}|{_canonicalize_url(raw_identifier)}"
    else:
        title = _normalize_text(record.get("title"))
        published = _normalize_text(record.get("published"))
        canonical_key = f"{source}|{title}|{published}"

    return hashlib.sha256(canonical_key.encode("utf-8")).hexdigest()


def _clean_record_value(value: Any) -> Any:
    """Convert pandas/numpy scalars and NaT/NaN into clean BSON-safe Python values."""
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        if pd.isna(value):
            return None
        dt = value.to_pydatetime()
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    if isinstance(value, float) and math.isnan(value):
        return None
    if hasattr(value, "item") and not isinstance(value, (bytes, bytearray, str)):
        try:
            return _clean_record_value(value.item())
        except (TypeError, ValueError):
            logger.debug("Could not convert %r with .item(); storing as-is.", type(value))
    if isinstance(value, list):
        return [_clean_record_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _clean_record_value(v) for k, v in value.items()}
    return value


def ensure_indexes(db: Any) -> None:
    """Create required MongoDB indexes idempotently."""
    db.documents.create_index([("doc_id", ASCENDING)], unique=True)
    db.documents.create_index([("analyzed_topics", ASCENDING)])
    db.documents.create_index([("title", ASCENDING)])
    db.documents.create_index([("technologies", ASCENDING)])
    db.documents.create_index([("published", ASCENDING)])
    db.documents.create_index([("source", ASCENDING)])
    db.documents.create_index([("updated_at", ASCENDING)])
    db.topics.create_index([("topic_key", ASCENDING)], unique=True)
    # One cached synthesis per topic; the input hash decides whether it is reused.
    db.syntheses.create_index([("topic_key", ASCENDING)], unique=True)


def get_db_connection(mongo_uri: str | None = None, db_name: str | None = None) -> Any:
    """Connect to MongoDB and ensure indexes exist on the documents collection."""
    uri = mongo_uri or os.getenv("MONGO_URI", config.MONGO_URI)
    database_name = db_name or os.getenv("MONGO_DB_NAME", config.MONGO_DB_NAME)
    client = MongoClient(uri, serverSelectionTimeoutMS=config.MONGO_TIMEOUT_MS)
    db = client[database_name]
    try:
        ensure_indexes(db)
    except Exception as exc:  # pragma: no cover - surfaced on real DB ops if down
        logger.warning("Could not verify MongoDB indexes immediately: %s", exc)
    return db


def prepare_document_record(record: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Normalize a single document record with deterministic SHA-256 ID and UTC timestamp."""
    timestamp = now or datetime.now(timezone.utc)
    cleaned: dict[str, Any] = {
        str(k): _clean_record_value(v)
        for k, v in record.items()
        if k not in {"_id", "created_at"}
    }

    raw_id = cleaned.get("id")
    is_url = isinstance(raw_id, str) and raw_id.startswith(("http://", "https://"))
    if is_url and not cleaned.get("source_url"):
        cleaned["source_url"] = raw_id

    doc_id = generate_document_id(cleaned)
    cleaned["doc_id"] = doc_id
    if not cleaned.get("id"):
        cleaned["id"] = doc_id

    # A DataFrame column mixing integer TRLs with None (no TRL applies) becomes
    # float64, so 4 arrives as 4.0; store whole numbers as integers again.
    trl = cleaned.get("TRL")
    if isinstance(trl, float) and trl.is_integer():
        cleaned["TRL"] = int(trl)

    if "authors" in cleaned and isinstance(cleaned["authors"], list):
        cleaned["authors"] = [str(a).strip() for a in cleaned["authors"] if a is not None and str(a).strip()]

    cleaned["updated_at"] = timestamp
    return cleaned


def save_to_db(df: pd.DataFrame, *, db: Any | None = None, topic: str | None = None) -> int:
    """Idempotently upsert a DataFrame of analyzed documents into MongoDB.

    When ``topic`` is given, it is added to each document's ``analyzed_topics``
    (a set, so re-runs don't duplicate it) and the topic views can find papers
    that never spell the topic out. Returns the number of newly inserted or
    modified documents.
    """
    if df is None or df.empty:
        logger.info("No data to save.")
        return 0

    try:
        target_db = db if db is not None else get_db_connection()
        now = datetime.now(timezone.utc)
        records = df.to_dict("records")

        affected_count = 0
        for raw_record in records:
            prepared = prepare_document_record(raw_record, now=now)
            doc_id = prepared["doc_id"]
            update: dict[str, Any] = {
                "$set": prepared,
                "$setOnInsert": {"created_at": now},
            }
            if topic:
                # $set and $addToSet may not touch the same field in one update.
                prepared.pop("analyzed_topics", None)
                update["$addToSet"] = {"analyzed_topics": topic.strip().lower()}
            result = target_db.documents.update_one({"doc_id": doc_id}, update, upsert=True)
            if getattr(result, "upserted_id", None) is not None or getattr(result, "modified_count", 0) > 0:
                affected_count += 1

        logger.info("Upserted/updated %s documents in database.", affected_count)
        return affected_count

    except Exception as exc:
        logger.error("Error saving to database: %s", exc)
        return 0


def record_topic(topic: str, *, db: Any | None = None) -> None:
    """Remember that ``topic`` was analyzed so ``GET /api/topics`` can list it.

    Documents are matched to topics at read time, so this only stores the topic
    string and when it was last run. Failures are logged, never raised.
    """
    clean = re.sub(r"\s+", " ", str(topic or "")).strip()
    if not clean:
        return
    try:
        target_db = db if db is not None else get_db_connection()
        now = datetime.now(timezone.utc)
        target_db.topics.update_one(
            {"topic_key": clean.casefold()},
            {"$set": {"topic": clean, "last_analyzed_at": now}, "$setOnInsert": {"created_at": now}},
            upsert=True,
        )
    except Exception as exc:
        logger.error("Error recording topic: %s", exc)
