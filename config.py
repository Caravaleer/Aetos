"""Centralized configuration for AETOS, read from environment variables.

Nothing here opens a network connection, so importing it is safe in tests.
"""

from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()

_DEFAULT_ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_origins(raw: str | None) -> list[str]:
    if not raw:
        return list(_DEFAULT_ORIGINS)
    origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
    if "*" in origins:
        raise ValueError("ALLOWED_ORIGINS must list explicit origins; '*' is not accepted.")
    return origins or list(_DEFAULT_ORIGINS)


def _optional(name: str) -> str | None:
    value = os.getenv(name, "").strip()
    return value or None


# External data sources
ARXIV_API_URL: str = os.getenv("ARXIV_API_URL", "http://export.arxiv.org/api/query")
# Google Patents scraping needs Selenium plus a local Chrome; disable where absent.
AETOS_ENABLE_PATENTS: bool = _parse_bool(os.getenv("AETOS_ENABLE_PATENTS"), default=True)

# Database & queue
MONGO_URI: str = os.getenv("MONGO_URI", "mongodb://localhost:27017/")
MONGO_DB_NAME: str = os.getenv("MONGO_DB_NAME", "aetos_db")
# Atlas from a cold serverless function (DNS SRV lookup + TLS) can exceed 2s.
MONGO_TIMEOUT_MS: int = int(os.getenv("MONGO_TIMEOUT_MS", "5000"))
CELERY_BROKER_URL: str = os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0")
CELERY_RESULT_BACKEND: str = os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/0")

# When true, POST /api/analyze runs the pipeline inside the request instead of
# enqueuing a Celery task. Intended for single-process local development only.
SYNC_FALLBACK: bool = _parse_bool(os.getenv("SYNC_FALLBACK"), default=False)

# LLM, retry and rate-limit settings
GEMINI_API_KEY: str | None = _optional("GEMINI_API_KEY")
AETOS_GEMINI_MODEL: str = os.getenv("AETOS_GEMINI_MODEL", "gemini-3.5-flash-lite")
AETOS_MAX_RETRIES: int = int(os.getenv("AETOS_MAX_RETRIES", "3"))
AETOS_RETRY_BASE_DELAY: float = float(os.getenv("AETOS_RETRY_BASE_DELAY", "1.0"))
AETOS_RETRY_MAX_DELAY: float = float(os.getenv("AETOS_RETRY_MAX_DELAY", "30.0"))
# Upper bound on Gemini requests per minute, shared by all threads in a process.
AETOS_LLM_REQUESTS_PER_MINUTE: float = float(os.getenv("AETOS_LLM_REQUESTS_PER_MINUTE", "30"))
# Maximum number of retries one analysis job may spend across all of its documents.
AETOS_JOB_RETRY_BUDGET: int = int(os.getenv("AETOS_JOB_RETRY_BUDGET", "10"))

# API security
API_PORT: int = int(os.getenv("API_PORT", "5000"))
ALLOWED_ORIGINS: list[str] = _parse_origins(os.getenv("ALLOWED_ORIGINS"))
AETOS_REQUIRE_AUTH: bool = _parse_bool(os.getenv("AETOS_REQUIRE_AUTH"), default=True)
# Full-access key (read + write). Unset disables API-key auth.
AETOS_API_KEY: str | None = _optional("AETOS_API_KEY")
# Read-only token for local evaluation. Unset disables it.
AETOS_DEMO_TOKEN: str | None = _optional("AETOS_DEMO_TOKEN")
# HS256 signing secret for POST /api/auth/token. Unset disables token minting.
AETOS_JWT_SECRET: str | None = _optional("AETOS_JWT_SECRET")
AETOS_JWT_ALGORITHM: str = "HS256"
AETOS_JWT_EXP_SECONDS: int = int(os.getenv("AETOS_JWT_EXP_SECONDS", "3600"))
AETOS_MAX_DOCUMENTS: int = int(os.getenv("AETOS_MAX_DOCUMENTS", "100"))
# Cap on documents returned by a single topic query.
AETOS_QUERY_LIMIT: int = int(os.getenv("AETOS_QUERY_LIMIT", "500"))

SCOPE_READ_DOCUMENTS = "read:documents"
SCOPE_READ_ANALYTICS = "read:analytics"
SCOPE_WRITE_ANALYZE = "write:analyze"
ALL_SCOPES: tuple[str, ...] = (SCOPE_READ_DOCUMENTS, SCOPE_READ_ANALYTICS, SCOPE_WRITE_ANALYZE)
READ_ONLY_SCOPES: tuple[str, ...] = (SCOPE_READ_DOCUMENTS, SCOPE_READ_ANALYTICS)
