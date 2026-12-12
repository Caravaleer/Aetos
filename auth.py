"""Authentication, scope checks, input validation and JSON error helpers.

Credentials, in the order they are checked:

* ``X-API-Key: <AETOS_API_KEY>`` grants every scope.
* ``Authorization: Bearer <AETOS_DEMO_TOKEN>`` (or the same value in
  ``X-API-Key``) grants read-only scopes. Meant for local evaluation.
* ``Authorization: Bearer <JWT>`` minted by ``POST /api/auth/token`` grants the
  scopes listed in its ``scopes`` claim.

With ``AETOS_REQUIRE_AUTH=false`` a request with no credentials is treated as
an anonymous development session with every scope. Credentials that are sent
are still validated, so a misconfigured client fails loudly.
"""

from __future__ import annotations

import functools
import hmac
import re
import uuid
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import unquote

import jwt
from flask import Response, current_app, g, jsonify, request

import config

# Letters, digits, spaces and - _ . + only. Regex metacharacters such as
# * ? ( ) [ ] { } ^ $ | \ and control characters are rejected outright.
TOPIC_MAX_LENGTH = 100
_TOPIC_ALLOWLIST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 \-_.+]{0,99}$")
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9\-_]{1,128}$")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9\-_]{1,64}$")


class AetosAPIError(Exception):
    """Exception rendered as ``{"error": {type, code, message, param, request_id}}``."""

    def __init__(
        self,
        message: str,
        *,
        error_type: str = "invalid_request_error",
        code: str = "bad_request",
        status_code: int = 400,
        param: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.error_type = error_type
        self.code = code
        self.status_code = status_code
        self.param = param


class TopicValidationError(AetosAPIError):
    """Raised when a user-supplied topic fails validation."""

    def __init__(self, message: str) -> None:
        super().__init__(
            message,
            error_type="invalid_request_error",
            code="invalid_topic",
            status_code=400,
            param="topic",
        )


class AuthError(AetosAPIError):
    """Raised when credentials are missing, invalid, or lack a required scope."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "authentication_required",
        status_code: int = 401,
    ) -> None:
        super().__init__(
            message,
            error_type="authentication_error" if status_code == 401 else "permission_error",
            code=code,
            status_code=status_code,
        )


def get_request_id() -> str:
    """Return the request ID, accepting a well-formed client ``X-Request-Id``."""
    req_id = getattr(g, "request_id", None)
    if req_id:
        return str(req_id)
    incoming = request.headers.get("X-Request-Id", "").strip()
    if incoming and _REQUEST_ID_RE.fullmatch(incoming):
        g.request_id = incoming
    else:
        g.request_id = f"req_{uuid.uuid4().hex[:16]}"
    return g.request_id


def error_response(
    error_type: str,
    code: str,
    message: str,
    status_code: int,
    *,
    param: str | None = None,
) -> tuple[Response, int]:
    """Build the JSON error envelope used by every endpoint."""
    payload: dict[str, Any] = {
        "error": {
            "type": error_type,
            "code": code,
            "message": message,
            "request_id": get_request_id(),
        }
    }
    if param is not None:
        payload["error"]["param"] = param
    response = jsonify(payload)
    response.headers["X-Request-Id"] = payload["error"]["request_id"]
    return response, status_code


def validate_and_sanitize_topic(topic: str | None) -> tuple[str, str]:
    """Validate a topic and return ``(clean_topic, escaped_regex)``.

    The allowlist bounds length and charset; ``re.escape`` is applied on top so
    the value is always matched literally by MongoDB ``$regex`` (``C++`` becomes
    ``C\\+\\+``). Together these rule out regex injection and catastrophic
    backtracking patterns such as ``(a+)+$``.
    """
    if not isinstance(topic, str):
        raise TopicValidationError("Topic must be a non-empty string.")

    # Vercel's Python runtime hands Flask the path still percent-encoded, and in
    # production a space arrives encoded twice ("%2520"). Decode until stable
    # (bounded); safety comes from the allowlist below plus re.escape, which the
    # fully decoded value must still pass. `unquote`, not `unquote_plus`: "+" in
    # a path is a literal plus (C++).
    decoded = topic
    for _ in range(3):
        step = unquote(decoded)
        if step == decoded:
            break
        decoded = step
    cleaned = re.sub(r"\s+", " ", decoded).strip()
    if not cleaned:
        raise TopicValidationError("Topic must not be empty.")
    if len(cleaned) > TOPIC_MAX_LENGTH:
        raise TopicValidationError(f"Topic must be {TOPIC_MAX_LENGTH} characters or fewer.")
    if not _TOPIC_ALLOWLIST_RE.fullmatch(cleaned):
        raise TopicValidationError(
            "Topic contains disallowed characters. Use letters, digits, spaces, or - _ . +"
        )

    return cleaned, re.escape(cleaned)


def validate_job_id(job_id: str | None) -> str:
    """Validate job identifier format for polling endpoints."""
    if not isinstance(job_id, str) or not _JOB_ID_RE.fullmatch(job_id.strip()):
        raise AetosAPIError(
            "Invalid job_id format.",
            code="invalid_job_id",
            status_code=400,
            param="job_id",
        )
    return job_id.strip()


def verify_api_key(provided_key: str | None, expected_key: str | None) -> bool:
    """Constant-time comparison; an unset expected key never matches."""
    if not provided_key or not expected_key:
        return False
    return hmac.compare_digest(provided_key.strip().encode(), expected_key.strip().encode())


def _jwt_secret(secret: str | None = None) -> str:
    signing_secret = secret or current_app.config.get("AETOS_JWT_SECRET")
    if not signing_secret:
        raise AetosAPIError(
            "Token minting is disabled because AETOS_JWT_SECRET is not set.",
            error_type="api_error",
            code="jwt_not_configured",
            status_code=503,
        )
    return str(signing_secret)


def issue_jwt_token(
    *,
    subject: str = "aetos-api-client",
    scopes: Iterable[str] | None = None,
    secret: str | None = None,
    ttl_seconds: int | None = None,
) -> dict[str, Any]:
    """Mint a signed HS256 bearer token."""
    signing_secret = _jwt_secret(secret)
    expires_in = (
        ttl_seconds
        if ttl_seconds is not None
        else int(current_app.config.get("AETOS_JWT_EXP_SECONDS", config.AETOS_JWT_EXP_SECONDS))
    )
    granted = sorted(set(scopes)) if scopes is not None else list(config.ALL_SCOPES)
    now = datetime.now(timezone.utc)
    exp = now + timedelta(seconds=expires_in)

    claims = {
        "sub": subject,
        "iss": "aetos",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "jti": uuid.uuid4().hex,
        "scopes": granted,
    }
    token = jwt.encode(claims, signing_secret, algorithm=config.AETOS_JWT_ALGORITHM)

    return {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": expires_in,
        "expires_at": exp.isoformat(),
        "scopes": granted,
    }


def verify_jwt_token(token: str, *, secret: str | None = None) -> dict[str, Any]:
    """Decode and validate a signed HS256 bearer token."""
    signing_secret = secret or current_app.config.get("AETOS_JWT_SECRET")
    if not signing_secret:
        raise AuthError("Bearer tokens are not accepted by this server.", code="invalid_token")
    try:
        claims = jwt.decode(
            token,
            signing_secret,
            algorithms=[config.AETOS_JWT_ALGORITHM],
            issuer="aetos",
            options={"require": ["sub", "exp", "iat", "iss"]},
        )
        return dict(claims)
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("Bearer token has expired.", code="token_expired") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthError("Invalid Bearer token.", code="invalid_token") from exc


def authenticate_request() -> dict[str, Any]:
    """Resolve the caller's identity and scopes from request headers."""
    app_config = current_app.config
    api_key = app_config.get("AETOS_API_KEY")
    demo_token = app_config.get("AETOS_DEMO_TOKEN")

    api_key_header = request.headers.get("X-API-Key")
    auth_header = request.headers.get("Authorization", "")

    if api_key_header is not None:
        if verify_api_key(api_key_header, api_key):
            return {"subject": "api-key-client", "method": "api_key", "scopes": list(config.ALL_SCOPES)}
        if verify_api_key(api_key_header, demo_token):
            return {"subject": "demo", "method": "demo_token", "scopes": list(config.READ_ONLY_SCOPES)}
        raise AuthError("Invalid API key provided in X-API-Key header.", code="invalid_api_key")

    if auth_header:
        parts = auth_header.strip().split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise AuthError(
                "Authorization header must use the format 'Bearer <token>'.",
                code="malformed_authorization_header",
            )
        token = parts[1].strip()
        if verify_api_key(token, demo_token):
            return {"subject": "demo", "method": "demo_token", "scopes": list(config.READ_ONLY_SCOPES)}
        claims = verify_jwt_token(token)
        scopes = claims.get("scopes")
        if not isinstance(scopes, list):
            scopes = []
        return {
            "subject": claims.get("sub", "jwt-client"),
            "method": "jwt",
            "scopes": [s for s in scopes if s in config.ALL_SCOPES],
        }

    if app_config.get("AETOS_REQUIRE_AUTH", True):
        raise AuthError(
            "Authentication required. Provide X-API-Key or Authorization: Bearer <token>.",
            code="authentication_required",
        )

    return {"subject": "anonymous", "method": "none", "scopes": list(config.ALL_SCOPES)}


def require_auth(scope: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Route decorator: authenticate the request and require ``scope``."""
    if scope not in config.ALL_SCOPES:
        raise ValueError(f"Unknown scope: {scope}")

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            auth_ctx = authenticate_request()
            if scope not in auth_ctx["scopes"]:
                raise AuthError(
                    f"This credential lacks the '{scope}' scope.",
                    code="insufficient_scope",
                    status_code=403,
                )
            g.auth_context = auth_ctx
            return fn(*args, **kwargs)

        return wrapper

    return decorator
