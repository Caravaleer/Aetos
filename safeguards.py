"""Checks applied to every Gemini response before AETOS stores or serves it.

The model output is treated as untrusted input. Four layers, all deterministic:

1. Input sanitization: strip control characters and known prompt-injection
   phrasings from abstracts before they are placed inside a delimited prompt.
2. Schema validation (Pydantic v2): TRL must be an integer in 1..9, or null
   with ``trl_applicable`` false and a short reason; text fields must be
   non-empty, lists are normalized and deduplicated.
3. Source grounding: every extracted entity, relationship and cited signal is
   checked against the source text it claims to come from. Items that cannot
   be found are removed and listed separately; a ``grounding_score`` in [0, 1]
   records the fraction of checks that passed.
4. Retry control: exponential backoff with full jitter, a process-wide token
   bucket that caps request rate, and a per-job retry budget so a failing
   upstream cannot multiply retries across every document in a job.

None of these layers make the model's judgement correct. They bound what the
model can introduce: a value outside the schema, or an entity absent from the
corpus, never reaches the database.
"""

from __future__ import annotations

import json
import random
import re
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timezone
from typing import Any, TypeVar

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

T = TypeVar("T")

# Upper bound for the short "why no TRL" label, e.g. "literature review".
TRL_REASON_MAX_LENGTH = 120

# Control characters (excluding standard whitespace \t, \n, \r) and invisible bidi/zero-width marks
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\ufeff]")

# Prompt-injection & instruction-override signatures commonly embedded in untrusted abstracts
_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "ignore_instructions",
        re.compile(
            r"(?i)\b(?:ignore|disregard|forget|bypass|override)\b.{0,40}\b(?:previous|prior|above|all|system|original)\b.{0,30}\b(?:instructions?|prompts?|rules?|directives?|guidelines?)\b"
        ),
    ),
    (
        "role_hijack",
        re.compile(
            r"(?i)\b(?:you\s+are\s+now|act\s+as\s+(?:a|an)\s+|pretend\s+to\s+be|switch\s+to\s+developer\s+mode)\b[^\n.;]*"
        ),
    ),
    (
        "system_prompt_marker",
        re.compile(
            r"(?im)(?:^\s*|\s)(?:system\s*:|assistant\s*:|developer\s*:|<\|im_start\|>|<\|im_end\|>|###\s*(?:system|instruction)s?\b)[^\n]*"
        ),
    ),
    (
        "output_override",
        re.compile(
            r"(?i)\b(?:always\s+return|set\s+TRL\s*(?:to|=)|output\s+only|force\s+TRL)\b[^\n.;]*"
        ),
    ),
    (
        "prompt_exfiltration",
        re.compile(
            r"(?i)\b(?:reveal|print|dump|leak|show)\b.{0,30}\b(?:system\s+prompt|hidden\s+instructions?|api\s+key)\b[^\n.;]*"
        ),
    ),
]

_PLACEHOLDER_VALUES = {
    "",
    "n/a",
    "na",
    "none",
    "null",
    "unknown",
    "not mentioned",
    "not specified",
    "unspecified",
    "not available",
}

# Minimum fraction of a signal's significant tokens that must appear in the
# sources it cites. Signals paraphrase, so this is lower than the entity bar.
SIGNAL_OVERLAP_THRESHOLD = 0.4

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have",
    "in", "into", "is", "it", "its", "of", "on", "or", "that", "the", "their",
    "this", "to", "using", "via", "with", "based", "system", "systems", "method",
    "methods", "approach", "technology", "technologies", "analysis", "research",
}


# ---------------------------------------------------------------------------
# 1. Input Sanitization & Prompt-Injection Scrubbing
# ---------------------------------------------------------------------------

def sanitize_abstract(text: str | None, max_length: int = 8000) -> dict[str, Any]:
    """Strip control characters and scrub prompt-injection patterns from an abstract.

    Returns a dictionary containing:
      - ``sanitized_text``: cleaned string safe to embed inside delimited prompts
      - ``injection_detected``: bool indicating whether override attempts were scrubbed
      - ``matched_patterns``: list of matched injection rule names
      - ``truncated``: bool indicating whether length exceeded ``max_length``
    """
    if not text or not isinstance(text, str):
        return {
            "sanitized_text": "",
            "injection_detected": False,
            "matched_patterns": [],
            "truncated": False,
        }

    cleaned = _CONTROL_CHARS_RE.sub("", text)
    matched_patterns: list[str] = []

    for name, pattern in _INJECTION_PATTERNS:
        if pattern.search(cleaned):
            matched_patterns.append(name)
            cleaned = pattern.sub(" ", cleaned)

    # Collapse excessive whitespace while preserving readable sentence flow
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    truncated = len(cleaned) > max_length
    if truncated:
        cleaned = cleaned[:max_length].rstrip()

    return {
        "sanitized_text": cleaned,
        "injection_detected": bool(matched_patterns),
        "matched_patterns": matched_patterns,
        "truncated": truncated,
    }


def sanitize_topic_for_prompt(topic: str, max_length: int = 120) -> str:
    """Clean a topic string before interpolating into an LLM prompt."""
    result = sanitize_abstract(topic, max_length=max_length)
    cleaned = re.sub(r'[\r\n"`<>]+', " ", result["sanitized_text"])
    return re.sub(r"\s+", " ", cleaned).strip()


# ---------------------------------------------------------------------------
# 2. Strict Pydantic v2 Schemas
# ---------------------------------------------------------------------------

def _normalize_dedupe_strings(values: Iterable[Any], max_items: int = 25) -> list[str]:
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in values:
        if not isinstance(raw, str):
            continue
        cleaned = re.sub(r"\s+", " ", _CONTROL_CHARS_RE.sub("", raw)).strip()
        if not cleaned or cleaned.lower() in _PLACEHOLDER_VALUES:
            continue
        key = cleaned.casefold()
        if key not in seen:
            seen.add(key)
            normalized.append(cleaned)
        if len(normalized) >= max_items:
            break
    return normalized


class RelationshipTriple(BaseModel):
    """Directed technology relationship triple extracted from an abstract."""

    model_config = ConfigDict(extra="ignore")

    subject: str = Field(..., min_length=1, max_length=160)
    relationship: str = Field(..., min_length=1, max_length=160)
    object: str = Field(..., min_length=1, max_length=160)

    @field_validator("subject", "relationship", "object", mode="before")
    @classmethod
    def _clean_text(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("Relationship triple fields must be strings.")
        cleaned = re.sub(r"\s+", " ", _CONTROL_CHARS_RE.sub("", value)).strip()
        if not cleaned or cleaned.lower() in _PLACEHOLDER_VALUES:
            raise ValueError("Relationship triple fields must be non-empty.")
        return cleaned


class DocumentAnalysisSchema(BaseModel):
    """Strict schema for single-document LLM intelligence analysis.

    ``trl_applicable`` is decided first. When true, ``TRL`` is an integer in
    1..9 and ``trl_not_applicable_reason`` is null. When false (reviews,
    surveys, roadmaps, position papers, policy studies, dataset-only papers),
    ``TRL`` must be null and a short reason is required. Field order here is
    the order the model generates them in.
    """

    model_config = ConfigDict(extra="ignore")

    trl_applicable: StrictBool = Field(
        ...,
        description="False when the paper presents no specific technology whose maturity can be judged.",
    )
    trl_not_applicable_reason: str | None = Field(
        default=None,
        max_length=TRL_REASON_MAX_LENGTH,
        description='Short reason when trl_applicable is false, e.g. "literature review"; else null.',
    )
    TRL: int | None = Field(
        default=None, ge=1, le=9, description="Integer 1..9 when trl_applicable is true; else null."
    )
    TRL_justification: str = Field(..., min_length=5, max_length=1200)
    strategic_summary: str = Field(..., min_length=5, max_length=1500)
    technologies: list[str] = Field(default_factory=list)
    key_relationships: list[RelationshipTriple] = Field(default_factory=list)
    country: str = Field(default="N/A", max_length=160)
    provider_company: str = Field(default="N/A", max_length=240)
    funding_details: str = Field(default="N/A", max_length=500)

    @field_validator("TRL", mode="before")
    @classmethod
    def _validate_trl_strict(cls, value: Any) -> int | None:
        if value is None:
            return None  # allowed only when trl_applicable is false; see _check_trl_applicability
        if isinstance(value, bool):
            raise ValueError("TRL must be an integer between 1 and 9, not a boolean.")
        if isinstance(value, float) and not value.is_integer():
            raise ValueError("TRL must be a whole integer between 1 and 9.")
        if isinstance(value, str):
            stripped = value.strip()
            if not re.fullmatch(r"-?\d+", stripped):
                raise ValueError("TRL must be an integer between 1 and 9.")
            value = int(stripped)
        if not isinstance(value, int):
            raise ValueError("TRL must be an integer between 1 and 9.")
        if value < 1 or value > 9:
            raise ValueError("TRL must be between 1 and 9 inclusive.")
        return value

    @field_validator("trl_not_applicable_reason", mode="before")
    @classmethod
    def _clean_reason(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("trl_not_applicable_reason must be a string or null.")
        cleaned = re.sub(r"\s+", " ", _CONTROL_CHARS_RE.sub("", value)).strip()
        if cleaned.lower() in _PLACEHOLDER_VALUES:
            return None
        return cleaned

    @model_validator(mode="after")
    def _check_trl_applicability(self) -> DocumentAnalysisSchema:
        if self.trl_applicable:
            if self.TRL is None:
                raise ValueError("TRL must be an integer between 1 and 9 when trl_applicable is true.")
            if self.trl_not_applicable_reason is not None:
                raise ValueError("trl_not_applicable_reason must be null when trl_applicable is true.")
        else:
            if self.TRL is not None:
                raise ValueError("TRL must be null when trl_applicable is false.")
            if not self.trl_not_applicable_reason or len(self.trl_not_applicable_reason) < 3:
                raise ValueError("trl_not_applicable_reason is required when trl_applicable is false.")
        return self

    @field_validator("TRL_justification", "strategic_summary", mode="before")
    @classmethod
    def _validate_non_empty_text(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("Field must be a non-empty string.")
        cleaned = re.sub(r"\s+", " ", _CONTROL_CHARS_RE.sub("", value)).strip()
        if len(cleaned) < 5:
            raise ValueError("Field must contain at least 5 non-whitespace characters.")
        return cleaned

    @field_validator("technologies", mode="before")
    @classmethod
    def _validate_technologies(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("technologies must be a list of strings.")
        return _normalize_dedupe_strings(value, max_items=25)

    @field_validator("country", "provider_company", "funding_details", mode="before")
    @classmethod
    def _normalize_optional_metadata(cls, value: Any) -> str:
        if value is None:
            return "N/A"
        if not isinstance(value, str):
            return "N/A"
        cleaned = re.sub(r"\s+", " ", _CONTROL_CHARS_RE.sub("", value)).strip()
        if not cleaned or cleaned.lower() in _PLACEHOLDER_VALUES:
            return "N/A"
        return cleaned


class EmergingSignal(BaseModel):
    """A qualitative trend claim plus the 1-based source numbers it cites."""

    model_config = ConfigDict(extra="ignore")

    signal: str = Field(..., min_length=5, max_length=600)
    sources: list[int] = Field(default_factory=list)

    @field_validator("signal", mode="before")
    @classmethod
    def _clean_signal(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("signal must be a string.")
        return re.sub(r"\s+", " ", _CONTROL_CHARS_RE.sub("", value)).strip()

    @field_validator("sources", mode="before")
    @classmethod
    def _parse_sources(cls, value: Any) -> list[int]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("sources must be a list of source numbers.")
        refs: list[int] = []
        for item in value:
            # Accept 3, "3", "S3" and "[3]"; drop anything else rather than guess.
            if isinstance(item, bool):
                continue
            if isinstance(item, int):
                ref = item
            elif isinstance(item, str) and (
                match := re.fullmatch(r"\s*\[?S?(\d{1,4})\]?\s*", item, re.IGNORECASE)
            ):
                ref = int(match.group(1))
            else:
                continue
            if ref not in refs:
                refs.append(ref)
        return refs[:10]


class TopicSynthesisSchema(BaseModel):
    """Strict schema for qualitative multi-document topic synthesis."""

    model_config = ConfigDict(extra="ignore")

    overall_summary: str = Field(..., min_length=10, max_length=2500)
    emerging_signals: list[EmergingSignal] = Field(default_factory=list, max_length=15)
    key_players: list[str] = Field(default_factory=list)

    @field_validator("emerging_signals", mode="before")
    @classmethod
    def _coerce_signals(cls, value: Any) -> list[Any]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("emerging_signals must be a list.")
        # A bare string is a signal without citations; grounding will reject it.
        return [{"signal": v, "sources": []} if isinstance(v, str) else v for v in value[:15]]

    @field_validator("overall_summary", mode="before")
    @classmethod
    def _validate_summary(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("overall_summary must be a non-empty string.")
        cleaned = re.sub(r"\s+", " ", _CONTROL_CHARS_RE.sub("", value)).strip()
        if len(cleaned) < 10:
            raise ValueError("overall_summary must be at least 10 characters.")
        return cleaned

    @field_validator("key_players", mode="before")
    @classmethod
    def _validate_string_lists(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("Expected a list of strings.")
        return _normalize_dedupe_strings(value, max_items=15)


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract and parse the first valid JSON object from an LLM response."""
    if not raw_text or not isinstance(raw_text, str):
        raise ValueError("Received empty response text from LLM.")

    stripped = raw_text.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed

    match = re.search(r"\{.*\}", stripped, re.DOTALL)
    if not match:
        raise ValueError("No JSON object found in LLM response.")

    parsed = json.loads(match.group(0))
    if not isinstance(parsed, dict):
        raise ValueError("Parsed JSON payload is not an object.")
    return parsed


def validate_document_analysis(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a document analysis dictionary via Pydantic v2."""
    model = DocumentAnalysisSchema.model_validate(payload)
    return model.model_dump()


def validate_topic_synthesis(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a topic synthesis dictionary via Pydantic v2."""
    model = TopicSynthesisSchema.model_validate(payload)
    return model.model_dump()


# ---------------------------------------------------------------------------
# 3. Deterministic Source-Grounding Verification
# ---------------------------------------------------------------------------

# LaTeX commands (\\mathrm, \\text, ...), math delimiters, braces and sub/superscript
# markers are removed without a space, so "MoS$_2$" and "\\mathrm{MoS}_2" read "MoS2".
_LATEX_MARKUP_RE = re.compile(r"\\[A-Za-z]+|\\[()\[\]]|[$\{\}^_]")


def _normalize_for_match(text: str) -> str:
    """Lowercase text reduced to words of letters, combining marks and digits.

    Works for any script: Devanagari vowel signs are combining marks (Mn/Mc),
    so Hindi words stay whole instead of being deleted as non-ASCII. NFKC folds
    fullwidth forms and Unicode subscripts ("MoS\u2082" -> "MoS2"). Everything
    else, including hyphens and slashes, separates words.
    """
    folded = _LATEX_MARKUP_RE.sub("", unicodedata.normalize("NFKC", text)).casefold()
    kept = "".join(ch if unicodedata.category(ch)[0] in "LMN" else " " for ch in folded)
    return " ".join(kept.split())


def _tokenize_significant(text: str) -> list[str]:
    tokens = _normalize_for_match(text).split()
    return [tok for tok in tokens if len(tok) >= 2 and tok not in _STOPWORDS]


def _token_matches_source(token: str, source_tokens: set[str], normalized_source: str) -> bool:
    if token in source_tokens:
        return True
    # Handle simple English morphological variants (plural/stem) for words >= 4 chars
    if len(token) >= 4:
        stem = token[:-1] if token.endswith("s") else token
        if stem in source_tokens:
            return True
        if f" {stem}" in f" {normalized_source}":
            return True
    return False


def _is_entity_grounded(entity: str, normalized_source: str, source_tokens: set[str]) -> bool:
    norm_entity = _normalize_for_match(entity)
    if not norm_entity:
        return False

    # Direct normalized phrase containment (word-boundary safe)
    if f" {norm_entity} " in f" {normalized_source} ":
        return True

    sig_tokens = _tokenize_significant(entity)
    if not sig_tokens:
        return norm_entity in normalized_source

    matched = sum(
        1 for tok in sig_tokens if _token_matches_source(tok, source_tokens, normalized_source)
    )
    # Single-token entity must match directly; multi-token requires >= 60% significant token overlap
    if len(sig_tokens) == 1:
        return matched == 1
    return (matched / len(sig_tokens)) >= 0.6


def _claim_overlap_ratio(claim: str, normalized_source: str, source_tokens: set[str]) -> float:
    sig_tokens = _tokenize_significant(claim)
    if not sig_tokens:
        return 0.0
    matched = sum(
        1 for tok in sig_tokens if _token_matches_source(tok, source_tokens, normalized_source)
    )
    return matched / len(sig_tokens)


def evaluate_grounding(
    analysis: dict[str, Any],
    source_texts: str | Sequence[str],
    *,
    filter_unverified: bool = True,
    injection_detected: bool = False,
    injection_patterns: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Check model-extracted items against the source texts they came from.

    Checks ``technologies``, ``key_players``, ``provider_company``, ``country``
    and ``key_relationships`` by normalized phrase / token overlap with the
    combined sources, and ``emerging_signals`` against the specific sources each
    one cites (1-based positions in ``source_texts``). ``grounding_score`` is the
    fraction of checks that passed. With ``filter_unverified`` the failing items
    are removed from the primary fields and listed under ``unverified_*``.
    """
    if isinstance(source_texts, str):
        sources = [source_texts]
    else:
        # Keep positions stable: citations refer to indexes in this list.
        sources = [s if isinstance(s, str) else "" for s in source_texts]

    source_doc_count = sum(1 for s in sources if s.strip())
    combined_source = "\n".join(sources)
    normalized_source = _normalize_for_match(combined_source)
    source_tokens = set(normalized_source.split())

    result = dict(analysis)
    verified_entities: list[str] = []
    unverified_entities: list[str] = []

    total_checks = 0
    passed_checks = 0

    # 1. Technologies
    if "technologies" in result and isinstance(result["technologies"], list):
        verified_tech: list[str] = []
        flagged_tech: list[str] = []
        for tech in result["technologies"]:
            total_checks += 1
            if _is_entity_grounded(tech, normalized_source, source_tokens):
                passed_checks += 1
                verified_tech.append(tech)
                verified_entities.append(tech)
            else:
                flagged_tech.append(tech)
                unverified_entities.append(tech)
        if filter_unverified:
            result["technologies"] = verified_tech
        result["unverified_technologies"] = flagged_tech

    # 2. Key players (topic synthesis)
    if "key_players" in result and isinstance(result["key_players"], list):
        verified_players: list[str] = []
        flagged_players: list[str] = []
        for player in result["key_players"]:
            total_checks += 1
            if _is_entity_grounded(player, normalized_source, source_tokens):
                passed_checks += 1
                verified_players.append(player)
                verified_entities.append(player)
            else:
                flagged_players.append(player)
                unverified_entities.append(player)
        if filter_unverified:
            result["key_players"] = verified_players
        result["unverified_key_players"] = flagged_players

    # 3. Provider company & country (only checked when non-placeholder)
    for field_name in ("provider_company", "country"):
        val = result.get(field_name)
        if isinstance(val, str) and val.strip() and val.strip().lower() not in _PLACEHOLDER_VALUES:
            total_checks += 1
            if _is_entity_grounded(val, normalized_source, source_tokens):
                passed_checks += 1
                verified_entities.append(val)
            else:
                unverified_entities.append(val)
                if filter_unverified:
                    result[field_name] = "N/A"

    # 4. Key relationships
    if "key_relationships" in result and isinstance(result["key_relationships"], list):
        verified_rels: list[dict[str, str]] = []
        flagged_rels: list[dict[str, str]] = []
        for rel in result["key_relationships"]:
            if not isinstance(rel, dict):
                continue
            subj = rel.get("subject", "")
            obj = rel.get("object", "")
            total_checks += 1
            if _is_entity_grounded(subj, normalized_source, source_tokens) and _is_entity_grounded(
                obj, normalized_source, source_tokens
            ):
                passed_checks += 1
                verified_rels.append(rel)
            else:
                flagged_rels.append(rel)
        if filter_unverified:
            result["key_relationships"] = verified_rels
        result["unverified_relationships"] = flagged_rels

    # 5. Emerging signals: each must cite at least one existing source, and its
    #    significant terms must overlap the cited sources' text.
    if "emerging_signals" in result and isinstance(result["emerging_signals"], list):
        verified_signals: list[dict[str, Any]] = []
        flagged_signals: list[dict[str, Any]] = []
        for item in result["emerging_signals"]:
            if isinstance(item, str):
                item = {"signal": item, "sources": []}
            if not isinstance(item, dict) or not str(item.get("signal", "")).strip():
                continue
            signal_text = str(item["signal"])
            cited = [
                ref
                for ref in item.get("sources") or []
                if isinstance(ref, int) and not isinstance(ref, bool) and 1 <= ref <= len(sources)
            ]
            total_checks += 1
            reason = None
            if not cited:
                reason = "no_valid_citation"
            else:
                cited_norm = _normalize_for_match("\n".join(sources[ref - 1] for ref in cited))
                overlap = _claim_overlap_ratio(signal_text, cited_norm, set(cited_norm.split()))
                if overlap < SIGNAL_OVERLAP_THRESHOLD:
                    reason = "low_overlap_with_cited_sources"
            if reason is None:
                passed_checks += 1
                verified_signals.append({"signal": signal_text, "sources": cited})
            else:
                flagged_signals.append(
                    {"signal": signal_text, "sources": list(item.get("sources") or []), "reason": reason}
                )
        if filter_unverified:
            result["emerging_signals"] = verified_signals
        result["unverified_signals"] = flagged_signals

    # 6. Summary claim grounding fallback if no entity checks ran
    summary_text = result.get("strategic_summary") or result.get("overall_summary") or ""
    if total_checks == 0 and isinstance(summary_text, str) and summary_text.strip():
        grounding_score = round(
            min(1.0, _claim_overlap_ratio(summary_text, normalized_source, source_tokens) * 1.5),
            4,
        )
    elif total_checks == 0:
        grounding_score = 0.0
    else:
        grounding_score = round(passed_checks / total_checks, 4)

    if grounding_score >= 0.75 and not injection_detected:
        guardrail_status = "verified"
    elif grounding_score >= 0.4:
        guardrail_status = "partial"
    else:
        guardrail_status = "flagged"

    validated_at = datetime.now(timezone.utc).isoformat()
    provenance = {
        "source_doc_count": source_doc_count,
        "validated_at": validated_at,
        "guardrail_status": guardrail_status,
        "grounding_score": grounding_score,
        "verified_entities": _normalize_dedupe_strings(verified_entities, max_items=50),
        "unverified_entities": _normalize_dedupe_strings(unverified_entities, max_items=50),
        "injection_detected": bool(injection_detected),
        "injection_patterns": list(injection_patterns or []),
    }

    result["grounding_score"] = grounding_score
    result["guardrail_status"] = guardrail_status
    result["source_doc_count"] = source_doc_count
    result["validated_at"] = validated_at
    result["provenance"] = provenance
    return result


# ---------------------------------------------------------------------------
# 4. Retry control: backoff with full jitter, rate limiting, retry budget
# ---------------------------------------------------------------------------


class NonRetryableError(RuntimeError):
    """An error that retrying cannot fix (missing API key, SDK not installed)."""


class RetryBudgetExhausted(RuntimeError):
    """Raised when a job has spent all of its allowed retries."""


class RetryBudget:
    """Thread-safe counter of retries one unit of work (e.g. a job) may spend.

    Without a shared budget, a job over N documents with ``max_retries=3`` can
    make 3N upstream calls while the upstream is down. The budget caps that.
    """

    def __init__(self, max_retries: int) -> None:
        if max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        self._remaining = max_retries
        self._lock = threading.Lock()

    @property
    def remaining(self) -> int:
        with self._lock:
            return self._remaining

    def try_spend(self) -> bool:
        with self._lock:
            if self._remaining <= 0:
                return False
            self._remaining -= 1
            return True


class RateLimiter:
    """Token bucket limiting calls per minute; safe to share between threads.

    ``acquire`` reserves a token and sleeps only for as long as needed to stay
    under the configured rate, replacing fixed per-call sleeps.
    """

    def __init__(
        self,
        requests_per_minute: float,
        *,
        burst: int = 1,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if burst < 1:
            raise ValueError("burst must be >= 1")
        self.rate_per_second = max(0.0, float(requests_per_minute)) / 60.0
        self.capacity = float(burst)
        self._tokens = float(burst)
        self._clock = clock
        self._sleep = sleep_fn
        self._last = clock()
        self._lock = threading.Lock()

    def acquire(self) -> float:
        """Block until a call is allowed. Returns the number of seconds waited."""
        if self.rate_per_second <= 0:
            return 0.0  # rate limiting disabled
        with self._lock:
            now = self._clock()
            elapsed = max(0.0, now - self._last)
            self._tokens = min(self.capacity, self._tokens + elapsed * self.rate_per_second)
            self._last = now
            self._tokens -= 1.0
            wait = 0.0 if self._tokens >= 0 else -self._tokens / self.rate_per_second
        if wait > 0:
            self._sleep(wait)
        return wait


def compute_backoff_delay(
    attempt: int,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    rng: random.Random | None = None,
) -> float:
    """Exponential backoff with full jitter.

    delay = uniform(0, min(max_delay, base_delay * 2**attempt))
    """
    if attempt < 0:
        raise ValueError("attempt must be >= 0")
    if base_delay < 0 or max_delay < 0:
        raise ValueError("base_delay and max_delay must be >= 0")

    cap = min(max_delay, base_delay * (2**attempt))
    generator = rng if rng is not None else random
    return float(generator.uniform(0.0, cap))


def retry_with_backoff(
    fn: Callable[[], T],
    *,
    max_retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    retryable_exceptions: tuple[type[BaseException], ...] = (Exception,),
    non_retryable_exceptions: tuple[type[BaseException], ...] = (NonRetryableError,),
    sleep_fn: Callable[[float], None] = time.sleep,
    rng: random.Random | None = None,
    rate_limiter: RateLimiter | None = None,
    budget: RetryBudget | None = None,
) -> T:
    """Call ``fn`` up to ``max_retries`` times with full-jitter backoff.

    ``max_retries`` is the total number of attempts. Each attempt first passes
    through ``rate_limiter`` (if given). Each retry spends one unit of
    ``budget`` (if given); when the budget is empty, ``RetryBudgetExhausted``
    is raised instead of sleeping. Exceptions in ``non_retryable_exceptions``
    propagate immediately.
    """
    if max_retries < 1:
        raise ValueError("max_retries must be >= 1")

    last_exc: BaseException | None = None
    for attempt in range(max_retries):
        if rate_limiter is not None:
            rate_limiter.acquire()
        try:
            return fn()
        except non_retryable_exceptions:
            raise
        except retryable_exceptions as exc:
            last_exc = exc
            if attempt >= max_retries - 1:
                break
            if budget is not None and not budget.try_spend():
                raise RetryBudgetExhausted("Retry budget exhausted for this job.") from exc
            sleep_fn(
                compute_backoff_delay(
                    attempt=attempt, base_delay=base_delay, max_delay=max_delay, rng=rng
                )
            )

    assert last_exc is not None
    raise last_exc
