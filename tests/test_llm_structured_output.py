"""google-genai request shape, structured-output parsing and per-call usage accounting."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pandas as pd
import pytest
from google.genai import errors as genai_errors

import intelligence
import worker
from llm_usage import CallRecord, UsageMeter, summarize, tokens_from_response
from safeguards import DocumentAnalysisSchema, RateLimiter, TopicSynthesisSchema

ABSTRACT = (
    "Researchers at the University of Bristol demonstrate a silicon nitride integrated photonic "
    "chip that generates entangled photon pairs in a microring resonator and packages it with "
    "fiber arrays for quantum key distribution testbeds in the United Kingdom, funded by EPSRC."
)

VALID_PAYLOAD = {
    "trl_applicable": True,
    "trl_not_applicable_reason": None,
    "TRL": 4,
    "TRL_justification": "Component validated in a laboratory testbed.",
    "strategic_summary": "Packaged photonic sources move QKD toward field use.",
    "technologies": ["Microring Resonator", "Quantum Key Distribution", "Warp Drive"],
    "key_relationships": [],
    "country": "United Kingdom",
    "provider_company": "University of Bristol",
    "funding_details": "EPSRC",
}

USAGE = {
    "prompt_token_count": 300,
    "candidates_token_count": 120,
    "thoughts_token_count": None,
    "total_token_count": 420,
}


class FakeClient:
    """Mimics ``google.genai.Client`` closely enough for ``client.models.generate_content``."""

    def __init__(self, responses, usage=None):
        self._responses = list(responses)
        self._usage = usage if usage is not None else USAGE
        self.calls: list[dict] = []
        self.models = self

    def generate_content(self, *, model, contents, config):
        self.calls.append({"model": model, "contents": contents, "config": config})
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return SimpleNamespace(text=nxt, usage_metadata=SimpleNamespace(**self._usage))


def _walk(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


@pytest.mark.parametrize("model_cls", [DocumentAnalysisSchema, TopicSynthesisSchema])
def test_response_schema_is_derived_from_pydantic_and_uses_supported_keywords(model_cls):
    schema = intelligence.response_schema_for(model_cls)
    assert set(schema["properties"]) == set(model_cls.model_fields)
    assert schema["required"] == list(schema["properties"])
    for node in _walk(schema):
        assert "$ref" not in node and "$defs" not in node
        assert set(node) <= intelligence._SUPPORTED_SCHEMA_KEYS | set(schema["properties"]) | {
            "subject", "relationship", "object", "signal", "sources",
        }


def test_document_schema_carries_trl_bounds_and_allows_not_applicable():
    props = intelligence.DOCUMENT_RESPONSE_SCHEMA["properties"]
    trl = props["TRL"]
    assert {"type": "integer", "minimum": 1, "maximum": 9} in trl["anyOf"]
    assert {"type": "null"} in trl["anyOf"]
    assert props["trl_applicable"]["type"] == "boolean"
    reason_types = {option["type"] for option in props["trl_not_applicable_reason"]["anyOf"]}
    assert reason_types == {"string", "null"}
    # The applicability decision is generated first and every field is required.
    assert list(props)[:3] == ["trl_applicable", "trl_not_applicable_reason", "TRL"]
    assert set(intelligence.DOCUMENT_RESPONSE_SCHEMA["required"]) == set(props)
    rel = intelligence.DOCUMENT_RESPONSE_SCHEMA["properties"]["key_relationships"]["items"]
    assert rel["required"] == ["subject", "relationship", "object"]


def test_extraction_requests_json_with_schema_and_parses_the_response():
    client = FakeClient([json.dumps(VALID_PAYLOAD)])
    meter = UsageMeter()
    result = intelligence.get_gemini_analysis(ABSTRACT, client=client, usage=meter)

    call = client.calls[0]
    assert call["model"] == intelligence.config.AETOS_GEMINI_MODEL
    assert call["config"]["response_mime_type"] == "application/json"
    assert call["config"]["response_json_schema"] is intelligence.DOCUMENT_RESPONSE_SCHEMA
    assert ABSTRACT in call["contents"]

    assert result["TRL"] == 4
    # Structured output does not replace grounding: the unsupported entity is still removed.
    assert "Warp Drive" not in result["technologies"]
    assert "Warp Drive" in result["unverified_technologies"]
    assert meter.summary() == {
        "calls": 1,
        "invalid_responses": 0,
        "failed_calls": 0,
        "prompt_tokens": 300,
        "output_tokens": 120,
        "thoughts_tokens": 0,
        "total_tokens": 420,
        "llm_latency_s": meter.records[0].latency_s,
    }


def test_schema_valid_json_with_out_of_range_trl_is_still_rejected_and_retried():
    bad = dict(VALID_PAYLOAD, TRL=11)
    client = FakeClient([json.dumps(bad), json.dumps(VALID_PAYLOAD)])
    meter = UsageMeter()
    result = intelligence.get_gemini_analysis(
        ABSTRACT, client=client, usage=meter, base_delay=0, sleep_fn=lambda _: None
    )
    assert result["TRL"] == 4
    summary = meter.summary()
    assert summary["calls"] == 2
    assert summary["invalid_responses"] == 1
    assert summary["total_tokens"] == 840  # rejected responses still cost tokens


def test_transport_errors_are_counted_without_tokens():
    client = FakeClient([ConnectionError("reset"), json.dumps(VALID_PAYLOAD)])
    meter = UsageMeter()
    intelligence.get_gemini_analysis(
        ABSTRACT, client=client, usage=meter, base_delay=0, sleep_fn=lambda _: None
    )
    records = meter.records
    assert [r.outcome for r in records] == ["error", "ok"]
    assert records[0].total_tokens == 0


def test_client_errors_that_cannot_succeed_are_not_retried():
    rejected = genai_errors.ClientError(
        401, {"error": {"code": 401, "message": "API key not valid", "status": "UNAUTHENTICATED"}}
    )
    client = FakeClient([rejected, json.dumps(VALID_PAYLOAD)])
    sleeps: list[float] = []
    result = intelligence.get_gemini_analysis(ABSTRACT, client=client, sleep_fn=sleeps.append)
    assert result["guardrail_status"] == "error"
    assert "rejected (401" in result["error"]
    assert len(client.calls) == 1 and sleeps == []


def test_rate_limited_requests_are_retried():
    throttled = genai_errors.ClientError(
        429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}}
    )
    client = FakeClient([throttled, json.dumps(VALID_PAYLOAD)])
    result = intelligence.get_gemini_analysis(ABSTRACT, client=client, base_delay=0, sleep_fn=lambda _: None)
    assert result["TRL"] == 4
    assert len(client.calls) == 2


def test_synthesis_uses_its_schema_and_reports_usage(sample_documents):
    payload = {
        "overall_summary": "Quantum key distribution is moving from satellites to metro fiber.",
        "emerging_signals": [
            {"signal": "Photonic repeaters extend quantum key distribution", "sources": [1]}
        ],
        "key_players": ["MIT"],
    }
    client = FakeClient([json.dumps(payload)])
    res = intelligence.get_gemini_topic_synthesis(
        [d["summary"] for d in sample_documents], "quantum", client=client
    )
    assert client.calls[0]["config"]["response_json_schema"] is intelligence.SYNTHESIS_RESPONSE_SCHEMA
    assert res["status"] == "ok"
    assert res["usage"]["calls"] == 1
    assert res["usage"]["total_tokens"] == 420


def test_tokens_from_response_handles_missing_metadata():
    assert tokens_from_response(SimpleNamespace(text="{}")) == {
        "prompt_tokens": 0, "output_tokens": 0, "thoughts_tokens": 0, "total_tokens": 0,
    }
    meta = SimpleNamespace(
        prompt_token_count=10, candidates_token_count=5, thoughts_token_count=7, total_token_count=None
    )
    assert tokens_from_response(SimpleNamespace(usage_metadata=meta))["total_tokens"] == 22


def test_summarize_aggregates_outcomes_tokens_and_latency():
    records = [
        CallRecord("ok", 1.25, 100, 40, 0, 140),
        CallRecord("invalid", 0.5, 90, 30, 10, 130),
        CallRecord("error", 2.0),
    ]
    assert summarize(records) == {
        "calls": 3,
        "invalid_responses": 1,
        "failed_calls": 1,
        "prompt_tokens": 190,
        "output_tokens": 70,
        "thoughts_tokens": 10,
        "total_tokens": 270,
        "llm_latency_s": 3.75,
    }


def test_analysis_job_reports_aggregated_usage(in_memory_db, monkeypatch):
    rows = [
        {"id": f"https://arxiv.org/abs/2401.0000{i}", "title": f"Paper {i}", "summary": ABSTRACT,
         "published": f"2024-01-0{i + 1}", "source": "arxiv"}
        for i in range(3)
    ]
    monkeypatch.setattr(worker, "fetch_arxiv_data", lambda topic, max_results: pd.DataFrame(rows))
    monkeypatch.setattr(worker, "fetch_patent_data", lambda topic, max_results: pd.DataFrame())
    # The second document needs one retry after an unparseable response.
    valid = json.dumps(VALID_PAYLOAD)
    client = FakeClient([valid, "not json", valid, valid])
    monkeypatch.setattr(intelligence, "_get_client", lambda: client)
    monkeypatch.setattr(intelligence, "_SHARED_RATE_LIMITER", RateLimiter(0))
    monkeypatch.setattr(intelligence.config, "AETOS_RETRY_BASE_DELAY", 0.0)

    result = worker.execute_analysis_pipeline("photonics", num_documents=3, db=in_memory_db)

    assert result["analyzed"] == 3
    usage = result["llm_usage"]
    assert usage["calls"] == 4
    assert usage["invalid_responses"] == 1
    assert usage["prompt_tokens"] == 1200
    assert usage["total_tokens"] == 1680
    assert usage["llm_latency_s"] >= 0


REVIEW_ABSTRACT = (
    "This review surveys integrated quantum photonics, summarising progress in silicon nitride "
    "waveguides, microring resonator photon sources and superconducting detectors, and sets out a "
    "roadmap of open challenges for quantum key distribution and photonic quantum computing over "
    "the coming decade."
)

NOT_APPLICABLE_PAYLOAD = {
    "trl_applicable": False,
    "trl_not_applicable_reason": "literature review",
    "TRL": None,
    "TRL_justification": "A review and roadmap; it presents no single technology to assess.",
    "strategic_summary": "Maps open challenges for integrated quantum photonics.",
    "technologies": ["Microring Resonator", "Quantum Key Distribution"],
    "key_relationships": [],
    "country": "N/A",
    "provider_company": "N/A",
    "funding_details": "N/A",
}


def test_extraction_prompt_states_when_trl_does_not_apply_and_the_rubric():
    client = FakeClient([json.dumps(NOT_APPLICABLE_PAYLOAD)])
    intelligence.get_gemini_analysis(REVIEW_ABSTRACT, client=client)
    prompt = client.calls[0]["contents"]
    for rule in (
        "literature reviews, surveys, tutorials, roadmaps, position or white papers",
        "pure social-science or policy studies",
        "dataset or benchmark only",
        "trl_applicable to false, TRL to null",
        "Do not invent a TRL",
        "1 Basic principles observed",
        "3 Proof of concept",
        "9 Proven in operation: deployed and used in production at scale",
        "simulation-only work is usually 2-3",
    ):
        assert rule in prompt, rule
    assert REVIEW_ABSTRACT in prompt


def test_not_applicable_analysis_is_validated_grounded_and_counts_as_success():
    client = FakeClient([json.dumps(NOT_APPLICABLE_PAYLOAD)])
    result = intelligence.get_gemini_analysis(REVIEW_ABSTRACT, client=client)
    assert result["trl_applicable"] is False
    assert result["TRL"] is None
    assert result["trl_not_applicable_reason"] == "literature review"
    assert result["guardrail_status"] == "verified"
    assert intelligence.analysis_succeeded(result)


def test_not_applicable_response_with_an_invented_trl_is_rejected_and_retried():
    invented = dict(NOT_APPLICABLE_PAYLOAD, TRL=8)
    client = FakeClient([json.dumps(invented), json.dumps(NOT_APPLICABLE_PAYLOAD)])
    meter = UsageMeter()
    result = intelligence.get_gemini_analysis(
        REVIEW_ABSTRACT, client=client, usage=meter, base_delay=0, sleep_fn=lambda _: None
    )
    assert result["TRL"] is None and result["trl_applicable"] is False
    assert meter.summary()["invalid_responses"] == 1


def test_analysis_succeeded_uses_guardrail_status_not_trl():
    review = {"TRL": None, "trl_applicable": False, "guardrail_status": "partial"}
    assert intelligence.analysis_succeeded(review)
    assert intelligence.analysis_succeeded({"TRL": 4, "guardrail_status": "flagged"})
    assert not intelligence.analysis_succeeded({"TRL": 4, "guardrail_status": "error"})
    assert not intelligence.analysis_succeeded({"TRL": None, "guardrail_status": "skipped"})
    assert not intelligence.analysis_succeeded(None)


def test_analysis_job_stores_not_applicable_documents(in_memory_db, monkeypatch):
    rows = [
        {"id": "https://arxiv.org/abs/2401.00001", "title": "Packaged photonic source", "summary": ABSTRACT,
         "published": "2024-01-01", "source": "arxiv"},
        {"id": "https://arxiv.org/abs/2401.00002", "title": "Roadmap on quantum photonics",
         "summary": REVIEW_ABSTRACT, "published": "2024-02-01", "source": "arxiv"},
    ]
    monkeypatch.setattr(worker, "fetch_arxiv_data", lambda topic, max_results: pd.DataFrame(rows))
    monkeypatch.setattr(worker, "fetch_patent_data", lambda topic, max_results: pd.DataFrame())
    client = FakeClient([json.dumps(VALID_PAYLOAD), json.dumps(NOT_APPLICABLE_PAYLOAD)])
    monkeypatch.setattr(intelligence, "_get_client", lambda: client)
    monkeypatch.setattr(intelligence, "_SHARED_RATE_LIMITER", RateLimiter(0))

    result = worker.execute_analysis_pipeline("photonics", num_documents=2, db=in_memory_db)

    assert result["analyzed"] == 2 and result["saved"] == 2 and result["failed"] == 0
    assert result["trl_scored"] == 1 and result["trl_not_applicable"] == 1
    review = in_memory_db.documents.find_one({"title": "Roadmap on quantum photonics"})
    assert review["trl_applicable"] is False
    assert review["TRL"] is None
    assert review["trl_not_applicable_reason"] == "literature review"
    scored = in_memory_db.documents.find_one({"title": "Packaged photonic source"})
    # The TRL column mixes 4 and None, which pandas turns into floats; it is stored as an int.
    assert scored["TRL"] == 4 and isinstance(scored["TRL"], int)
    assert scored["trl_applicable"] is True
