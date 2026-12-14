"""Topic synthesis caching: reuse while inputs are unchanged, regenerate when they change."""

from __future__ import annotations

from datetime import datetime, timezone

from test_api_security import DEMO, FULL, _make_client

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

    first = client.get("/api/analytics/synthesis/quantum", headers=FULL).get_json()["synthesis"]
    second = client.get("/api/analytics/synthesis/quantum", headers=FULL).get_json()["synthesis"]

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

    client.get("/api/analytics/synthesis/quantum", headers=FULL)
    in_memory_db.documents.update_one(
        {"doc_id": "a" * 64}, {"$set": {"updated_at": datetime(2025, 6, 1, tzinfo=timezone.utc)}}
    )
    refreshed = client.get("/api/analytics/synthesis/quantum", headers=FULL).get_json()["synthesis"]

    assert len(calls) == 2
    assert refreshed["cached"] is False
    assert refreshed["overall_summary"] == "Synthesis number 2 for quantum."
    # Still one cache entry per topic: the new result replaced the old one.
    assert in_memory_db.syntheses.count_documents({}) == 1

    again = client.get("/api/analytics/synthesis/quantum", headers=FULL).get_json()["synthesis"]
    assert again["cached"] is True and len(calls) == 2


def test_new_source_document_invalidates_the_cache(in_memory_db, sample_documents, monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(api_module, "get_gemini_topic_synthesis", _fake_synthesis_factory(calls))
    client = _make_client(in_memory_db, _with_updated_at(sample_documents[:2]))

    client.get("/api/analytics/synthesis/quantum", headers=FULL)
    in_memory_db.documents.insert_one(_with_updated_at(sample_documents[2:])[0])
    client.get("/api/analytics/synthesis/quantum", headers=FULL)

    assert len(calls) == 2
    assert len(calls[1]) == 3


def test_failed_syntheses_are_not_cached(in_memory_db, sample_documents, monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(api_module, "get_gemini_topic_synthesis", _fake_synthesis_factory(calls, "error"))
    client = _make_client(in_memory_db, _with_updated_at(sample_documents))

    client.get("/api/analytics/synthesis/quantum", headers=FULL)
    body = client.get("/api/analytics/synthesis/quantum", headers=FULL).get_json()["synthesis"]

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

    resp = client.get("/api/analytics/synthesis/quantum", headers=FULL)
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


def test_read_only_token_never_calls_the_model(in_memory_db, sample_documents, monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(api_module, "get_gemini_topic_synthesis", _fake_synthesis_factory(calls))
    client = _make_client(in_memory_db, _with_updated_at(sample_documents))

    body = client.get("/api/analytics/synthesis/quantum", headers=DEMO).get_json()

    assert calls == []  # the public demo token must not spend model quota
    assert body["synthesis"]["status"] == "not_generated"
    assert body["analytics"]["method"] == "deterministic"  # charts are still served


def test_read_only_token_gets_the_operators_cached_synthesis(in_memory_db, sample_documents, monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(api_module, "get_gemini_topic_synthesis", _fake_synthesis_factory(calls))
    client = _make_client(in_memory_db, _with_updated_at(sample_documents))

    client.get("/api/analytics/synthesis/quantum", headers=FULL)
    demo = client.get("/api/analytics/synthesis/quantum", headers=DEMO).get_json()["synthesis"]

    assert len(calls) == 1
    assert demo["cached"] is True and demo["stale"] is False
    assert demo["overall_summary"] == "Synthesis number 1 for quantum."


def test_read_only_token_gets_a_stale_synthesis_instead_of_regenerating(
    in_memory_db, sample_documents, monkeypatch
):
    calls: list[list[str]] = []
    monkeypatch.setattr(api_module, "get_gemini_topic_synthesis", _fake_synthesis_factory(calls))
    client = _make_client(in_memory_db, _with_updated_at(sample_documents))
    client.get("/api/analytics/synthesis/quantum", headers=FULL)

    # New source papers change the input hash; a read-only caller must not regenerate.
    newer = datetime(2026, 6, 1, tzinfo=timezone.utc)
    in_memory_db.documents.update_many({}, {"$set": {"updated_at": newer}})
    demo = client.get("/api/analytics/synthesis/quantum", headers=DEMO).get_json()["synthesis"]

    assert len(calls) == 1
    assert demo["stale"] is True
    assert demo["overall_summary"] == "Synthesis number 1 for quantum."


def test_editing_the_prompt_invalidates_the_cache(sample_documents):
    sources = _with_updated_at(sample_documents)
    before = api_module.synthesis_input_hash(sources, "model-x", prompt_version="v1")
    assert before == api_module.synthesis_input_hash(sources, "model-x", prompt_version="v1")
    assert before != api_module.synthesis_input_hash(sources, "model-x", prompt_version="v2")


def test_prompt_version_tracks_the_template_and_schema():
    import intelligence

    version = intelligence._prompt_version(intelligence.SYNTHESIS_PROMPT_TEMPLATE, {"a": 1})
    assert version == intelligence._prompt_version(intelligence.SYNTHESIS_PROMPT_TEMPLATE, {"a": 1})
    assert version != intelligence._prompt_version(intelligence.SYNTHESIS_PROMPT_TEMPLATE + " ", {"a": 1})
    assert version != intelligence._prompt_version(intelligence.SYNTHESIS_PROMPT_TEMPLATE, {"a": 2})
