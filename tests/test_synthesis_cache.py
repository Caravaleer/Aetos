"""Topic synthesis caching: reuse while inputs are unchanged, regenerate when they change."""

from __future__ import annotations

from datetime import datetime, timezone

from test_api_security import DEMO, _make_client

import api as api_module


def _fake_synthesis_factory(calls: list[list[str]], status: str = "ok"):
    def _fake(summaries, topic):
        calls.append(list(summaries))
        return {
            "status": status,
            "overall_summary": f"Synthesis number {len(calls)} for {topic}.",
            "emerging_signals": [{"signal": "Metro fiber QKD deployments", "sources": [1]}],
            "unverified_signals": [],
            "key_players": [],
            "grounding_score": 1.0,
            "guardrail_status": "verified",
            "usage": {"calls": 1, "total_tokens": 1234, "llm_latency_s": 1.5},
        }

    return _fake


def _with_updated_at(documents):
    stamp = datetime(2025, 1, 1, tzinfo=timezone.utc)
    return [{**doc, "updated_at": stamp} for doc in documents]


def test_second_request_is_served_from_cache(in_memory_db, sample_documents, monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(api_module, "get_gemini_topic_synthesis", _fake_synthesis_factory(calls))
    client = _make_client(in_memory_db, _with_updated_at(sample_documents))

    first = client.get("/api/analytics/synthesis/quantum", headers=DEMO).get_json()["synthesis"]
    second = client.get("/api/analytics/synthesis/quantum", headers=DEMO).get_json()["synthesis"]

    assert len(calls) == 1
    assert first["cached"] is False
    assert second["cached"] is True
    assert second["overall_summary"] == first["overall_summary"]
    assert second["generated_at"] == first["generated_at"]
    # Usage recorded at generation time is kept with the cached copy.
    assert second["usage"]["total_tokens"] == 1234
    # Citations are still resolved to documents.
    assert second["emerging_signals"][0]["sources"][0]["doc_id"] == "c" * 64
    assert in_memory_db.syntheses.count_documents({}) == 1


def test_changed_source_document_invalidates_the_cache(in_memory_db, sample_documents, monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(api_module, "get_gemini_topic_synthesis", _fake_synthesis_factory(calls))
    client = _make_client(in_memory_db, _with_updated_at(sample_documents))

    client.get("/api/analytics/synthesis/quantum", headers=DEMO)
    in_memory_db.documents.update_one(
        {"doc_id": "a" * 64}, {"$set": {"updated_at": datetime(2025, 6, 1, tzinfo=timezone.utc)}}
    )
    refreshed = client.get("/api/analytics/synthesis/quantum", headers=DEMO).get_json()["synthesis"]

    assert len(calls) == 2
    assert refreshed["cached"] is False
    assert refreshed["overall_summary"] == "Synthesis number 2 for quantum."
    # Still one cache entry per topic: the new result replaced the old one.
    assert in_memory_db.syntheses.count_documents({}) == 1

    again = client.get("/api/analytics/synthesis/quantum", headers=DEMO).get_json()["synthesis"]
    assert again["cached"] is True and len(calls) == 2


def test_new_source_document_invalidates_the_cache(in_memory_db, sample_documents, monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(api_module, "get_gemini_topic_synthesis", _fake_synthesis_factory(calls))
    client = _make_client(in_memory_db, _with_updated_at(sample_documents[:2]))

    client.get("/api/analytics/synthesis/quantum", headers=DEMO)
    in_memory_db.documents.insert_one(_with_updated_at(sample_documents[2:])[0])
    client.get("/api/analytics/synthesis/quantum", headers=DEMO)

    assert len(calls) == 2
    assert len(calls[1]) == 3


def test_failed_syntheses_are_not_cached(in_memory_db, sample_documents, monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(api_module, "get_gemini_topic_synthesis", _fake_synthesis_factory(calls, "error"))
    client = _make_client(in_memory_db, _with_updated_at(sample_documents))

    client.get("/api/analytics/synthesis/quantum", headers=DEMO)
    body = client.get("/api/analytics/synthesis/quantum", headers=DEMO).get_json()["synthesis"]

    assert len(calls) == 2
    assert body["cached"] is False
    assert in_memory_db.syntheses.count_documents({}) == 0


def test_cache_outage_falls_back_to_generating(in_memory_db, sample_documents, monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(api_module, "get_gemini_topic_synthesis", _fake_synthesis_factory(calls))

    def _down(*args, **kwargs):
        raise RuntimeError("cache unavailable")

    monkeypatch.setattr(in_memory_db.syntheses, "find_one", _down)
    monkeypatch.setattr(in_memory_db.syntheses, "update_one", _down)
    client = _make_client(in_memory_db, _with_updated_at(sample_documents))

    resp = client.get("/api/analytics/synthesis/quantum", headers=DEMO)
    assert resp.status_code == 200
    assert resp.get_json()["synthesis"]["cached"] is False


def test_input_hash_depends_on_order_timestamps_and_model():
    docs = [
        {"doc_id": "a", "updated_at": {"$date": "2025-01-01T00:00:00Z"}},
        {"doc_id": "b", "updated_at": None},
    ]
    base = api_module.synthesis_input_hash(docs, "m1")
    assert base == api_module.synthesis_input_hash([dict(d) for d in docs], "m1")
    assert base != api_module.synthesis_input_hash(list(reversed(docs)), "m1")
    assert base != api_module.synthesis_input_hash(docs, "m2")
    bumped = [{**docs[0], "updated_at": {"$date": "2025-02-01T00:00:00Z"}}, docs[1]]
    assert base != api_module.synthesis_input_hash(bumped, "m1")
