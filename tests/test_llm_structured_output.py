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


def test_document_schema_carries_trl_bounds():
    trl = intelligence.DOCUMENT_RESPONSE_SCHEMA["properties"]["TRL"]
    assert trl == {"type": "integer", "minimum": 1, "maximum": 9}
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
