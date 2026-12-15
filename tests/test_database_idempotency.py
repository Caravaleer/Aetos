"""Idempotent upserts, deterministic document IDs and UTC timestamps (mongomock)."""

from __future__ import annotations

from datetime import timedelta, timezone

import pandas as pd

from database import ensure_indexes, generate_document_id, prepare_document_record, save_to_db


def test_generate_document_id_is_deterministic_sha256():
    doc_a = {
        "source": "arXiv",
        "id": "http://arxiv.org/abs/2401.12345v1",
        "title": "Quantum Repeaters",
    }
    doc_b = {
        "source": "arxiv",
        "id": "https://arxiv.org/abs/2401.12345v2/",
        "title": "Quantum Repeaters",
    }
    id_a = generate_document_id(doc_a)
    id_b = generate_document_id(doc_b)

    assert len(id_a) == 64
    assert all(c in "0123456789abcdef" for c in id_a)
    assert id_a == id_b


def test_generate_document_id_falls_back_to_title_and_published():
    doc = {"source": "google_patents", "title": "Solid State Battery", "published": "2024-03-01"}
    first = generate_document_id(doc)
    second = generate_document_id(
        {"source": "GOOGLE_PATENTS", "title": "  solid   state battery ", "published": "2024-03-01"}
    )
    assert first == second
    assert len(first) == 64


def test_save_to_db_idempotent_upserts_and_timezone_aware_utc(in_memory_db):
    df = pd.DataFrame(
        [
            {
                "id": "https://arxiv.org/abs/2402.00001v1",
                "title": "Optical Quantum Memory",
                "summary": "Optical quantum memory abstract.",
                "published": pd.Timestamp("2024-02-01"),
                "authors": ["Jane Doe", "John Smith"],
                "source": "arxiv",
                "TRL": 4,
            }
        ]
    )

    first_saved = save_to_db(df, db=in_memory_db)
    assert first_saved == 1
    assert in_memory_db.documents.count_documents({}) == 1

    stored_first = in_memory_db.documents.find_one({})
    assert stored_first["created_at"].utcoffset() == timedelta(0)
    assert stored_first["updated_at"].utcoffset() == timedelta(0)
    assert stored_first["source_url"] == "https://arxiv.org/abs/2402.00001v1"
    created_ts = stored_first["created_at"]

    # Re-running save_to_db with v2 of same paper updates in place without duplicating
    df_updated = pd.DataFrame(
        [
            {
                "id": "https://arxiv.org/abs/2402.00001v2",
                "title": "Optical Quantum Memory (Revised)",
                "summary": "Optical quantum memory abstract revised.",
                "published": pd.Timestamp("2024-02-01"),
                "authors": ["Jane Doe", "John Smith"],
                "source": "arxiv",
                "TRL": 5,
            }
        ]
    )
    second_saved = save_to_db(df_updated, db=in_memory_db)
    assert second_saved == 1
    assert in_memory_db.documents.count_documents({}) == 1

    stored_second = in_memory_db.documents.find_one({})
    assert stored_second["TRL"] == 5
    assert stored_second["doc_id"] == stored_first["doc_id"]
    assert stored_second["created_at"] == created_ts
    assert stored_second["updated_at"] >= stored_first["updated_at"]


def test_ensure_indexes_creates_unique_doc_id_index(in_memory_db):
    ensure_indexes(in_memory_db)
    indexes = in_memory_db.documents.index_information()
    doc_id_indexes = [info for info in indexes.values() if info["key"] == [("doc_id", 1)]]
    assert len(doc_id_indexes) == 1
    assert doc_id_indexes[0].get("unique") is True

    # Calling it again is a no-op rather than an error.
    ensure_indexes(in_memory_db)


def test_save_to_db_handles_empty_dataframe(in_memory_db):
    assert save_to_db(pd.DataFrame(), db=in_memory_db) == 0
    assert in_memory_db.documents.count_documents({}) == 0


def test_prepare_document_record_cleans_nan_values():
    rec = prepare_document_record(
        {"source": "arxiv", "title": "Test", "published": pd.NaT, "TRL": float("nan")}
    )
    assert rec["published"] is None
    assert rec["TRL"] is None
    assert rec["updated_at"].tzinfo == timezone.utc


def test_not_applicable_trl_is_stored_as_null_and_integer_trls_stay_integers(in_memory_db):
    df = pd.DataFrame(
        [
            {"id": "https://arxiv.org/abs/1", "title": "Prototype", "TRL": 4, "trl_applicable": True,
             "trl_not_applicable_reason": None},
            {"id": "https://arxiv.org/abs/2", "title": "A survey", "TRL": None, "trl_applicable": False,
             "trl_not_applicable_reason": "survey"},
        ]
    )
    assert df["TRL"].dtype == "float64"  # what pandas does to a column of 4 and None
    assert save_to_db(df, db=in_memory_db) == 2

    prototype = in_memory_db.documents.find_one({"title": "Prototype"})
    assert prototype["TRL"] == 4 and isinstance(prototype["TRL"], int)
    assert prototype["trl_applicable"] is True
    survey = in_memory_db.documents.find_one({"title": "A survey"})
    assert survey["TRL"] is None
    assert survey["trl_applicable"] is False
    assert survey["trl_not_applicable_reason"] == "survey"
