"""Per-call token and latency accounting for model requests.

Every attempt sent to the model (including retries and attempts whose response
failed validation) is recorded as one ``CallRecord``. A ``UsageMeter`` collects
records for one unit of work, such as an analysis job or a topic synthesis, and
summarizes them. Token counts come from the SDK's ``usage_metadata``; nothing
here estimates tokens or prices.
"""

from __future__ import annotations

import threading
from dataclasses import asdict, dataclass
from typing import Any

# Outcomes of one model call.
OUTCOME_OK = "ok"  # response received and passed schema validation
OUTCOME_INVALID = "invalid"  # response received but failed JSON parsing or validation
OUTCOME_ERROR = "error"  # the request itself failed (network, quota, server error)


@dataclass(frozen=True)
class CallRecord:
    outcome: str
    latency_s: float
    prompt_tokens: int = 0
    output_tokens: int = 0
    thoughts_tokens: int = 0
    total_tokens: int = 0


def _as_int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def tokens_from_response(response: Any) -> dict[str, int]:
    """Read token counts from a ``GenerateContentResponse.usage_metadata``.

    Fields the API leaves unset (``None``) count as zero. ``total_tokens``
    falls back to the sum of the parts when the API does not report it.
    """
    meta = getattr(response, "usage_metadata", None)
    prompt = _as_int(getattr(meta, "prompt_token_count", None))
    output = _as_int(getattr(meta, "candidates_token_count", None))
    thoughts = _as_int(getattr(meta, "thoughts_token_count", None))
    total = _as_int(getattr(meta, "total_token_count", None)) or (prompt + output + thoughts)
    return {
        "prompt_tokens": prompt,
        "output_tokens": output,
        "thoughts_tokens": thoughts,
        "total_tokens": total,
    }


class UsageMeter:
    """Thread-safe collector of ``CallRecord`` objects."""

    def __init__(self) -> None:
        self._records: list[CallRecord] = []
        self._lock = threading.Lock()

    def record(self, call: CallRecord) -> None:
        with self._lock:
            self._records.append(call)

    @property
    def records(self) -> list[CallRecord]:
        with self._lock:
            return list(self._records)

    def summary(self) -> dict[str, Any]:
        return summarize(self.records)


def summarize(records: list[CallRecord]) -> dict[str, Any]:
    """Aggregate call records into the figures reported by jobs and syntheses."""
    return {
        "calls": len(records),
        "invalid_responses": sum(1 for r in records if r.outcome == OUTCOME_INVALID),
        "failed_calls": sum(1 for r in records if r.outcome == OUTCOME_ERROR),
        "prompt_tokens": sum(r.prompt_tokens for r in records),
        "output_tokens": sum(r.output_tokens for r in records),
        "thoughts_tokens": sum(r.thoughts_tokens for r in records),
        "total_tokens": sum(r.total_tokens for r in records),
        "llm_latency_s": round(sum(r.latency_s for r in records), 3),
    }


def record_to_dict(call: CallRecord) -> dict[str, Any]:
    return asdict(call)
