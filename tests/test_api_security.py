"""API tests: topic validation, auth and scopes, CORS, job dispatch, analytics shape."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import jwt
import pytest

import api as api_module
import config
import worker
from auth import validate_and_sanitize_topic

API_KEY = "test-secret-api-key"
DEMO_TOKEN = "test-demo-readonly-token"
JWT_SECRET = "test-jwt-secret-key-at-least-32-bytes"


def _make_client(db, documents=None, **config_override):
    if documents:
        db.documents.insert_many([dict(doc) for doc in documents])
    settings = {
        "TESTING": True,
        "AETOS_REQUIRE_AUTH": True,
        "AETOS_API_KEY": API_KEY,
        "AETOS_DEMO_TOKEN": DEMO_TOKEN,
        "AETOS_JWT_SECRET": JWT_SECRET,
        "ALLOWED_ORIGINS": ["https://aetos.example.com"],
        "SYNC_FALLBACK": False,
    }
    settings.update(config_override)
    return api_module.create_app(db=db, config_override=settings).test_client()


FULL = {"X-API-Key": API_KEY}
DEMO = {"Authorization": f"Bearer {DEMO_TOKEN}"}


def _assert_error_envelope(resp, status, code=None):
    assert resp.status_code == status
    err = resp.get_json()["error"]
    assert {"type", "code", "message", "request_id"} <= err.keys()
    assert resp.headers["X-Request-Id"] == err["request_id"]
    if code:
        assert err["code"] == code
    return err


# ---------------------------------------------------------------------------
# Topic validation and regex escaping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "topic",
    ["(a+)+$", ".*", "quantum.*", '{"$ne": ""}', "topic[a-z]+", "^admin$", "a|b", "a" * 101, "   "],
)
def test_validator_rejects_regex_and_oversized_topics(topic):
    with pytest.raises(Exception) as exc_info:
        validate_and_sanitize_topic(topic)
    assert getattr(exc_info.value, "code", None) == "invalid_topic"


@pytest.mark.parametrize("topic", ["(a+)+$", "quantum.*", "topic[a-z]+", "a" * 101])
def test_malicious_topics_return_400_before_touching_mongo(in_memory_db, topic, monkeypatch):
    def _fail(*_args, **_kwargs):
        raise AssertionError("query must not run for an invalid topic")

    client = _make_client(in_memory_db)
    monkeypatch.setattr(in_memory_db.documents, "find", _fail)
    resp = client.get(f"/api/documents/{topic}", headers=FULL)
    err = _assert_error_envelope(resp, 400, "invalid_topic")
    assert err["param"] == "topic"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("quantum%20computing", "quantum computing"),  # Vercel passes the path still encoded
        ("quantum computing", "quantum computing"),  # local Flask has already decoded it
        ("C%2B%2B", "C++"),
        ("C++", "C++"),  # "+" in a path is a literal plus, not a space
    ],
)
def test_percent_encoded_topics_are_decoded_once(raw, expected):
    clean, _ = validate_and_sanitize_topic(raw)
    assert clean == expected


def test_double_encoded_topics_decode_fully():
    # Vercel delivers "quantum computing" as "quantum%2520computing".
    assert validate_and_sanitize_topic("quantum%2520computing")[0] == "quantum computing"


@pytest.mark.parametrize("raw", ["%2E%2A", "%252E%252A", "a%28b%29", "%25252525"])
def test_encoded_metacharacters_are_rejected_after_decoding(raw):
    # Decoding never bypasses the allowlist: the decoded value must still pass it.
    with pytest.raises(Exception) as exc_info:
        validate_and_sanitize_topic(raw)
    assert getattr(exc_info.value, "code", None) == "invalid_topic"


def test_regex_metacharacters_in_valid_topics_are_matched_literally(in_memory_db):
    clean, escaped = validate_and_sanitize_topic("C++ 2.0")
    assert clean == "C++ 2.0"
    assert escaped == r"C\+\+\ 2\.0"

    docs = [
        {"doc_id": "1", "title": "C++ compilers for embedded radar", "technologies": []},
        {"doc_id": "2", "title": "CCC compilers", "technologies": []},  # matches unescaped "C++"
        {"doc_id": "3", "title": "Version 2x0 firmware", "technologies": []},  # matches unescaped "2.0"
    ]
    client = _make_client(in_memory_db, docs)

    resp = client.get("/api/documents/C++", headers=FULL)
    assert resp.status_code == 200
    assert [d["doc_id"] for d in resp.get_json()] == ["1"]

    resp = client.get("/api/documents/2.0", headers=FULL)
    assert resp.status_code == 200
    assert resp.get_json() == []


def test_documents_query_is_capped(in_memory_db):
    docs = [{"doc_id": str(i), "title": f"quantum sensing {i}", "technologies": []} for i in range(7)]
    client = _make_client(in_memory_db, docs, AETOS_QUERY_LIMIT=5)
    resp = client.get("/api/documents/quantum", headers=FULL)
    assert len(resp.get_json()) == 5


# ---------------------------------------------------------------------------
# Authentication, scopes, CORS, request IDs
# ---------------------------------------------------------------------------


def test_healthz_is_public_and_echoes_request_id(in_memory_db, monkeypatch):
    monkeypatch.setattr(worker, "is_broker_available", lambda timeout=0.25: False)
    client = _make_client(in_memory_db)
    resp = client.get("/api/healthz", headers={"X-Request-Id": "req_custom_123"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["dependencies"] == {"mongodb": "up", "redis": "down"}
    assert data["auth_required"] is True
    assert data["request_id"] == "req_custom_123"
    assert resp.headers["X-Request-Id"] == "req_custom_123"


def test_malformed_request_id_is_replaced(in_memory_db):
    client = _make_client(in_memory_db)
    resp = client.get("/api/healthz", headers={"X-Request-Id": "bad id with spaces"})
    assert resp.headers["X-Request-Id"].startswith("req_")


def test_missing_and_invalid_credentials_are_rejected(in_memory_db, sample_documents):
    client = _make_client(in_memory_db, sample_documents)

    err = _assert_error_envelope(client.get("/api/documents/quantum"), 401, "authentication_required")
    assert err["type"] == "authentication_error"

    _assert_error_envelope(
        client.get("/api/documents/quantum", headers={"X-API-Key": "wrong"}), 401, "invalid_api_key"
    )
    _assert_error_envelope(
        client.get("/api/documents/quantum", headers={"Authorization": "Token abc"}),
        401,
        "malformed_authorization_header",
    )
    _assert_error_envelope(
        client.get("/api/documents/quantum", headers={"Authorization": "Bearer not-a-jwt"}),
        401,
        "invalid_token",
    )


def test_api_key_grants_full_access(in_memory_db, sample_documents):
    client = _make_client(in_memory_db, sample_documents)
    resp = client.get("/api/documents/quantum", headers=FULL)
    assert resp.status_code == 200
    assert len(resp.get_json()) == 3


def test_demo_token_is_read_only(in_memory_db, sample_documents, monkeypatch):
    monkeypatch.setattr(
        worker, "dispatch_analysis_job", lambda *a, **k: pytest.fail("must not dispatch")
    )
    client = _make_client(in_memory_db, sample_documents)

    assert client.get("/api/documents/quantum", headers=DEMO).status_code == 200
    assert client.get("/api/analytics/scurve/quantum", headers=DEMO).status_code == 200
    # Also accepted in X-API-Key for curl convenience.
    assert client.get("/api/documents/quantum", headers={"X-API-Key": DEMO_TOKEN}).status_code == 200

    err = _assert_error_envelope(
        client.post("/api/analyze/quantum", json={"num_documents": 5}, headers=DEMO),
        403,
        "insufficient_scope",
    )
    assert err["type"] == "permission_error"


def test_demo_token_disabled_when_unset(in_memory_db):
    client = _make_client(in_memory_db, AETOS_DEMO_TOKEN=None)
    _assert_error_envelope(client.get("/api/documents/quantum", headers=DEMO), 401, "invalid_token")


def test_jwt_minting_scopes_and_expiry(in_memory_db, sample_documents):
    client = _make_client(in_memory_db, sample_documents)

    _assert_error_envelope(
        client.post("/api/auth/token", json={"api_key": "wrong"}), 401, "invalid_api_key"
    )
    # The demo token cannot mint tokens.
    _assert_error_envelope(
        client.post("/api/auth/token", json={"api_key": DEMO_TOKEN}), 401, "invalid_api_key"
    )

    full = client.post("/api/auth/token", json={"api_key": API_KEY, "subject": "analyst-1"})
    assert full.status_code == 200
    assert set(full.get_json()["scopes"]) == set(config.ALL_SCOPES)
    bearer = {"Authorization": f"Bearer {full.get_json()['access_token']}"}
    assert client.get("/api/documents/quantum", headers=bearer).status_code == 200

    narrowed = client.post(
        "/api/auth/token", headers={"X-API-Key": API_KEY}, json={"scopes": ["read:documents"]}
    )
    narrow_bearer = {"Authorization": f"Bearer {narrowed.get_json()['access_token']}"}
    assert client.get("/api/documents/quantum", headers=narrow_bearer).status_code == 200
    _assert_error_envelope(
        client.get("/api/analytics/scurve/quantum", headers=narrow_bearer), 403, "insufficient_scope"
    )

    _assert_error_envelope(
        client.post("/api/auth/token", json={"api_key": API_KEY, "scopes": ["admin"]}),
        400,
        "invalid_scopes",
    )

    now = datetime.now(timezone.utc)
    expired = jwt.encode(
        {
            "sub": "analyst-1",
            "iss": "aetos",
            "iat": int((now - timedelta(hours=2)).timestamp()),
            "exp": int((now - timedelta(hours=1)).timestamp()),
            "scopes": list(config.ALL_SCOPES),
        },
        JWT_SECRET,
        algorithm=config.AETOS_JWT_ALGORITHM,
    )
    _assert_error_envelope(
        client.get("/api/documents/quantum", headers={"Authorization": f"Bearer {expired}"}),
        401,
        "token_expired",
    )

    forged = jwt.encode(
        {"sub": "x", "iss": "aetos", "iat": int(now.timestamp()), "exp": int(now.timestamp()) + 60},
        "a-different-secret-that-is-also-32-bytes",
        algorithm=config.AETOS_JWT_ALGORITHM,
    )
    _assert_error_envelope(
        client.get("/api/documents/quantum", headers={"Authorization": f"Bearer {forged}"}),
        401,
        "invalid_token",
    )


def test_token_minting_disabled_without_jwt_secret(in_memory_db):
    client = _make_client(in_memory_db, AETOS_JWT_SECRET=None)
    _assert_error_envelope(
        client.post("/api/auth/token", json={"api_key": API_KEY}), 503, "jwt_not_configured"
    )


def test_auth_optional_mode_allows_anonymous_but_still_checks_sent_credentials(in_memory_db):
    client = _make_client(in_memory_db, AETOS_REQUIRE_AUTH=False)
    assert client.get("/api/documents/quantum").status_code == 200
    _assert_error_envelope(
        client.get("/api/documents/quantum", headers={"X-API-Key": "wrong"}), 401, "invalid_api_key"
    )


def test_cors_allows_only_configured_origins(in_memory_db):
    client = _make_client(in_memory_db, ALLOWED_ORIGINS=["https://aetos.example.com"])
    allowed = client.get("/api/healthz", headers={"Origin": "https://aetos.example.com"})
    assert allowed.headers.get("Access-Control-Allow-Origin") == "https://aetos.example.com"

    denied = client.get("/api/healthz", headers={"Origin": "https://evil.attacker.test"})
    assert denied.headers.get("Access-Control-Allow-Origin") is None

    preflight = client.options(
        "/api/documents/quantum",
        headers={
            "Origin": "https://aetos.example.com",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization",
        },
    )
    assert preflight.headers.get("Access-Control-Allow-Origin") == "https://aetos.example.com"


def test_wildcard_origin_is_rejected_by_config_parser():
    with pytest.raises(ValueError):
        config._parse_origins("*")


# ---------------------------------------------------------------------------
# Job dispatch: 202 + status_url, SYNC_FALLBACK, queue unavailable
# ---------------------------------------------------------------------------


def test_analyze_enqueues_and_returns_202_with_status_url(in_memory_db, monkeypatch):
    monkeypatch.setattr(worker, "is_broker_available", lambda timeout=0.5: True)
    calls = []

    def _fake_delay(topic, num_documents=20):
        calls.append((topic, num_documents))
        return SimpleNamespace(id="celery-job-999")

    monkeypatch.setattr(worker.run_analysis_pipeline_task, "delay", _fake_delay)
    monkeypatch.setattr(
        worker,
        "execute_analysis_pipeline",
        lambda *a, **k: pytest.fail("must not run inline when async"),
    )

    class _FakeAsyncResult:
        def __init__(self, job_id, app=None):
            self.state = "PROGRESS"
            self.info = {"current": 2, "total": 10}

    monkeypatch.setattr(worker, "AsyncResult", _FakeAsyncResult)

    client = _make_client(in_memory_db)
    resp = client.post("/api/analyze/quantum sensing", json={"num_documents": 10}, headers=FULL)
    assert resp.status_code == 202
    data = resp.get_json()
    assert data["job_id"] == "celery-job-999"
    assert data["status"] == "queued"
    assert data["status_url"] == "/api/jobs/celery-job-999"
    assert resp.headers["Location"] == data["status_url"]
    assert calls == [("quantum sensing", 10)]

    poll = client.get(data["status_url"], headers=DEMO)
    assert poll.status_code == 200
    assert poll.get_json()["state"] == "PROGRESS"
    assert poll.get_json()["progress"] == {"current": 2, "total": 10}


def test_analyze_returns_503_when_queue_down_and_no_sync_fallback(in_memory_db, monkeypatch):
    monkeypatch.setattr(worker, "is_broker_available", lambda timeout=0.5: False)
    monkeypatch.setattr(
        worker, "execute_analysis_pipeline", lambda *a, **k: pytest.fail("must not run inline")
    )
    client = _make_client(in_memory_db)
    resp = client.post("/api/analyze/quantum", json={"num_documents": 4}, headers=FULL)
    err = _assert_error_envelope(resp, 503, "job_queue_unavailable")
    assert "SYNC_FALLBACK" in err["message"]

    _assert_error_envelope(
        client.get("/api/jobs/some-celery-id", headers=FULL), 503, "job_queue_unavailable"
    )


def test_sync_fallback_runs_inline_and_job_is_pollable(in_memory_db, monkeypatch):
    monkeypatch.setattr(
        worker,
        "execute_analysis_pipeline",
        lambda topic, num_documents=20, db=None: {"topic": topic, "saved": 4, "message": "Saved 4."},
    )
    client = _make_client(in_memory_db, SYNC_FALLBACK=True)
    resp = client.post("/api/analyze/quantum", json={"num_documents": 4}, headers=FULL)
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["mode"] == "sync"
    assert data["status"] == "completed"
    assert data["result"]["saved"] == 4
    assert data["job_id"].startswith("sync_")

    poll = client.get(data["status_url"], headers=FULL)
    assert poll.status_code == 200
    assert poll.get_json()["state"] == "SUCCESS"


@pytest.mark.parametrize("bad", [0, 101, "10", True, 2.5, None])
def test_analyze_validates_num_documents(in_memory_db, bad):
    client = _make_client(in_memory_db)
    resp = client.post("/api/analyze/quantum", json={"num_documents": bad}, headers=FULL)
    err = _assert_error_envelope(resp, 400, "invalid_num_documents")
    assert err["param"] == "num_documents"


def test_job_id_format_is_validated(in_memory_db):
    client = _make_client(in_memory_db)
    _assert_error_envelope(client.get("/api/jobs/bad$id", headers=FULL), 400, "invalid_job_id")


# ---------------------------------------------------------------------------
# Topic listing
# ---------------------------------------------------------------------------


def test_topics_lists_recorded_topics_with_document_counts(in_memory_db, sample_documents):
    from database import record_topic

    for topic in ("photonic", "quantum cryptography", "graphene"):
        record_topic(topic, db=in_memory_db)
    record_topic("  Quantum   Cryptography ", db=in_memory_db)  # same topic, re-run
    in_memory_db.topics.insert_one({"topic_key": "bad", "topic": "(a+)+$"})
    # Pin run times so the ordering does not depend on clock resolution.
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for offset, key in enumerate(("photonic", "graphene", "bad", "quantum cryptography")):
        in_memory_db.topics.update_one(
            {"topic_key": key}, {"$set": {"last_analyzed_at": base + timedelta(days=offset)}}
        )
    client = _make_client(in_memory_db, sample_documents)

    resp = client.get("/api/topics", headers=DEMO)
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["request_id"] == resp.headers["X-Request-Id"]
    # Newest run first; topics without matching documents or that fail validation are skipped.
    assert [(t["topic"], t["document_count"]) for t in body["topics"]] == [
        ("Quantum Cryptography", 3),
        ("photonic", 2),
    ]
    assert body["topics"][0]["last_analyzed_at"].endswith("+00:00")
    assert in_memory_db.topics.count_documents({"topic_key": "quantum cryptography"}) == 1


def test_topics_count_is_capped_at_query_limit(in_memory_db, sample_documents):
    from database import record_topic

    record_topic("quantum", db=in_memory_db)
    client = _make_client(in_memory_db, sample_documents, AETOS_QUERY_LIMIT=2)
    topics = client.get("/api/topics", headers=DEMO).get_json()["topics"]
    assert topics[0]["document_count"] == 2
    assert len(client.get("/api/documents/quantum", headers=DEMO).get_json()) == 2


def test_topics_requires_read_scope_and_is_empty_by_default(in_memory_db):
    client = _make_client(in_memory_db)
    _assert_error_envelope(client.get("/api/topics"), 401, "authentication_required")
    assert client.get("/api/topics", headers=DEMO).get_json()["topics"] == []


# ---------------------------------------------------------------------------
# Analytics endpoints
# ---------------------------------------------------------------------------


def test_analytics_endpoints_return_deterministic_results(in_memory_db, sample_documents):
    client = _make_client(in_memory_db, sample_documents)

    scurve = client.get("/api/analytics/scurve/quantum", headers=DEMO).get_json()
    assert [p["cumulative_count"] for p in scurve] == [1, 2, 3]

    convergence = client.get("/api/analytics/convergence/quantum", headers=DEMO).get_json()
    assert convergence[0]["strength"] == 2

    trl = client.get("/api/analytics/trl_progression/quantum", headers=DEMO).get_json()
    assert [p["avg_trl"] for p in trl["history"]] == [3.0, 5.0, 7.0]
    assert len(trl["forecast"]) == 3

    _assert_error_envelope(
        client.get("/api/analytics/scurve/nonexistent", headers=DEMO), 404, "documents_not_found"
    )


def test_not_applicable_trl_is_serialized_and_legacy_documents_default_to_applicable(
    in_memory_db, sample_documents
):
    review = dict(
        sample_documents[0],
        doc_id="d" * 64,
        id="https://arxiv.org/abs/2305.00004",
        source_url="https://arxiv.org/abs/2305.00004",
        title="Quantum Cryptography: A Review",
        published="2023-03-01",
        TRL=None,
        trl_applicable=False,
        trl_not_applicable_reason="literature review",
    )
    # sample_documents are legacy records: integer TRL, no trl_applicable field.
    client = _make_client(in_memory_db, [*sample_documents, review])

    docs = {d["title"]: d for d in client.get("/api/documents/quantum", headers=DEMO).get_json()}
    assert docs["Quantum Cryptography: A Review"]["TRL"] is None
    assert docs["Quantum Cryptography: A Review"]["trl_applicable"] is False
    assert docs["Quantum Cryptography: A Review"]["trl_not_applicable_reason"] == "literature review"
    legacy = docs["Post-Quantum Cryptography Hardware Accelerators"]
    assert legacy["TRL"] == 5 and legacy["trl_applicable"] is True
    assert legacy["trl_not_applicable_reason"] is None

    body = client.get("/api/analytics/synthesis/quantum?include_synthesis=false", headers=DEMO).get_json()
    trl = body["analytics"]["trl_progression"]
    assert [p["avg_trl"] for p in trl["history"]] == [3.0, 5.0, 7.0]  # the 2023 review adds no year
    assert trl["scored_documents"] == 3 and trl["not_applicable_documents"] == 1
    assert body["document_count"] == 4
    assert "left out" in body["analytics"]["notes"]["trl_progression"]


def test_synthesis_separates_deterministic_and_model_output(
    in_memory_db, sample_documents, monkeypatch
):
    captured = {}

    def _fake_synthesis(summaries, topic):
        captured["summaries"] = list(summaries)
        return {
            "status": "ok",
            "overall_summary": "Quantum cryptography is moving from lab to field.",
            "emerging_signals": [{"signal": "Metro fiber QKD deployments", "sources": [1, 99]}],
            "unverified_signals": [],
            "key_players": ["Thales Alenia"],
            "grounding_score": 1.0,
            "guardrail_status": "verified",
        }

    monkeypatch.setattr(api_module, "get_gemini_topic_synthesis", _fake_synthesis)
    client = _make_client(in_memory_db, sample_documents)

    body = client.get("/api/analytics/synthesis/quantum", headers=FULL).get_json()
    assert body["document_count"] == 3

    analytics = body["analytics"]
    assert analytics["method"] == "deterministic"
    assert analytics["s_curve"] == client.get("/api/analytics/scurve/quantum", headers=DEMO).get_json()
    assert "model" in analytics["notes"]["trl_progression"]
    assert not any(key.startswith("mock_") for key in body)

    synthesis = body["synthesis"]
    assert synthesis["method"] == "model_generated"
    # Newest document first, so source [1] is the 2024 patent.
    assert captured["summaries"][0].startswith("Thales Alenia")
    signal = synthesis["emerging_signals"][0]
    assert [s["ref"] for s in signal["sources"]] == [1]  # out-of-range ref 99 dropped
    assert signal["sources"][0]["doc_id"] == "c" * 64

    charts_only = client.get("/api/analytics/synthesis/quantum?include_synthesis=false", headers=DEMO)
    assert "synthesis" not in charts_only.get_json()


def test_synthesis_without_gemini_key_still_returns_charts(
    in_memory_db, sample_documents, monkeypatch
):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(config, "GEMINI_API_KEY", None)
    client = _make_client(in_memory_db, sample_documents)
    resp = client.get("/api/analytics/synthesis/quantum", headers=FULL)
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["synthesis"]["status"] == "unavailable"
    assert body["synthesis"]["emerging_signals"] == []
    assert len(body["analytics"]["s_curve"]) == 3


def test_pipeline_shares_one_retry_budget_and_drops_failed_documents(in_memory_db, monkeypatch):
    import pandas as pd

    abstract = " ".join(["photonic quantum repeaters extend metropolitan fiber links"] * 30)
    rows = [
        {"id": f"https://arxiv.org/abs/2401.0000{i}", "title": f"Paper {i}", "summary": abstract,
         "published": "2024-01-0" + str(i + 1), "source": "arxiv"}
        for i in range(3)
    ]
    monkeypatch.setattr(worker, "fetch_arxiv_data", lambda topic, max_results: pd.DataFrame(rows))
    monkeypatch.setattr(worker, "fetch_patent_data", lambda topic, max_results: pd.DataFrame())

    budgets = []

    def _fake_analysis(summary, budget=None, usage=None):
        budgets.append(budget)
        if len(budgets) == 2:
            return {"TRL": None, "guardrail_status": "error", "error": "upstream 503"}
        return {
            "trl_applicable": True,
            "TRL": 4,
            "technologies": ["Photonic Quantum Repeaters"],
            "grounding_score": 1.0,
            "guardrail_status": "verified",
        }

    monkeypatch.setattr(worker, "get_gemini_analysis", _fake_analysis)

    result = worker.execute_analysis_pipeline("quantum", num_documents=6, db=in_memory_db, retry_budget=4)
    assert result["analyzed"] == 2
    assert result["failed"] == 1
    assert result["last_error"] == "upstream 503"
    assert result["saved"] == 2
    assert in_memory_db.documents.count_documents({}) == 2
    # Every document in the job draws from the same budget object.
    assert len({id(b) for b in budgets}) == 1
    assert budgets[0].remaining == 4
    # The run is recorded so GET /api/topics can offer it.
    assert in_memory_db.topics.find_one({"topic_key": "quantum"})["topic"] == "quantum"


def test_documents_analyzed_for_a_topic_are_found_even_if_phrased_differently(in_memory_db):
    import pandas as pd

    from database import record_topic, save_to_db

    papers = pd.DataFrame(
        [
            {
                "id": "a1",
                "title": "High-capacity solid-state battery anodes",  # never says "solid state batteries"
                "summary": "s",
                "technologies": ["lithium metal anode"],
                "TRL": 3,
            },
            {"id": "a2", "title": "Unrelated optics", "summary": "s", "technologies": ["laser"], "TRL": 4},
        ]
    )
    save_to_db(papers.iloc[[0]], db=in_memory_db, topic="Solid State Batteries")
    save_to_db(papers.iloc[[1]], db=in_memory_db)  # analyzed for nothing: stays untagged
    record_topic("solid state batteries", db=in_memory_db)

    client = _make_client(in_memory_db)
    docs = client.get("/api/documents/solid state batteries", headers=DEMO).get_json()
    assert [d["title"] for d in docs] == ["High-capacity solid-state battery anodes"]
    topics = client.get("/api/topics", headers=DEMO).get_json()["topics"]
    assert topics == [
        {**topics[0], "topic": "solid state batteries", "document_count": 1},
    ]


def test_topic_tags_accumulate_without_duplicates(in_memory_db):
    import pandas as pd

    from database import save_to_db

    paper = pd.DataFrame([{"id": "p1", "title": "Graphene photonics", "summary": "s", "TRL": 4}])
    save_to_db(paper, db=in_memory_db, topic="photonics")
    save_to_db(paper, db=in_memory_db, topic="photonics")  # re-run
    save_to_db(paper, db=in_memory_db, topic="graphene")
    stored = in_memory_db.documents.find_one({})
    assert sorted(stored["analyzed_topics"]) == ["graphene", "photonics"]
