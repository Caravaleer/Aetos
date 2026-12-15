"""Flask REST API for AETOS.

* Topics are validated (length, charset) and ``re.escape``-d before any
  MongoDB ``$regex`` query.
* Every ``/api/*`` route except ``/api/healthz`` and ``/api/auth/token``
  requires a scope (see ``auth.py``). CORS is limited to ``ALLOWED_ORIGINS``.
* ``POST /api/analyze/<topic>`` enqueues a Celery job and returns 202 with
  ``job_id`` and ``status_url``. ``SYNC_FALLBACK=true`` runs it inline.
* ``GET /api/topics`` lists analyzed topics that still match stored documents.
* Analytics responses separate deterministic computations (``analytics``)
  from model-generated text (``synthesis``) so clients can label each.
* The synthesis is cached in the ``syntheses`` collection, keyed by topic and
  a hash of the exact source documents (doc_id + updated_at, in prompt order)
  and the model name. It is regenerated only when that hash changes.
* Errors use one envelope: ``{"error": {type, code, message, param, request_id}}``.

Run locally with ``python api.py`` or ``gunicorn "api:create_app()"``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

import pandas as pd
from bson import json_util
from flask import Flask, Response, g, jsonify, request
from flask_cors import CORS
from pymongo import MongoClient
from werkzeug.exceptions import HTTPException

import config
import worker
from analytics import (
    calculate_s_curve,
    calculate_trl_progression,
    find_technology_convergence,
)
from auth import (
    AetosAPIError,
    AuthError,
    error_response,
    get_request_id,
    issue_jwt_token,
    require_auth,
    validate_and_sanitize_topic,
    validate_job_id,
    verify_api_key,
)
from intelligence import (
    MAX_SYNTHESIS_SOURCES,
    SYNTHESIS_PROMPT_VERSION,
    _empty_synthesis,
    get_gemini_topic_synthesis,
)

logger = logging.getLogger(__name__)

TOPICS_LIST_LIMIT = 20

ANALYTICS_NOTES = {
    "s_curve": "Count of stored documents per publication year and running total.",
    "trl_progression": (
        "Yearly mean of per-document TRL scores with a least-squares linear trend, "
        "clamped to 1..9. The aggregation is deterministic; each input TRL was "
        "assigned by the model and schema-checked, not measured. Papers the model "
        "judged to have no applicable TRL (reviews, surveys, roadmaps, position "
        "papers, policy studies, dataset-only papers) are left out."
    ),
    "convergence": (
        "Pairs of technologies named together in the same document, weighted by "
        "document count. Technology names are model-extracted and kept only if "
        "found in the document's abstract."
    ),
}


def _serialize_mongo_docs(documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    serialized = json.loads(json_util.dumps(documents))
    for doc in serialized:
        # Documents stored before trl_applicable existed all carry an integer TRL.
        doc.setdefault("trl_applicable", True)
        doc.setdefault("trl_not_applicable_reason", None)
    return serialized


def _check_mongo_health(db: Any) -> str:
    try:
        db.command("ping")
        return "up"
    except Exception:
        return "down"


def _not_found(clean_topic: str) -> tuple[Response, int]:
    return error_response(
        "invalid_request_error",
        "documents_not_found",
        f"No documents found for topic '{clean_topic}'.",
        404,
        param="topic",
    )


def _published_sort_key(doc: dict[str, Any]) -> tuple[str, str]:
    published = doc.get("published")
    if isinstance(published, dict):
        published = published.get("$date")
    return (str(published or ""), str(doc.get("doc_id") or ""))


def synthesis_input_hash(
    sources: list[dict[str, Any]], model_name: str, prompt_version: str = SYNTHESIS_PROMPT_VERSION
) -> str:
    """Hash of everything the synthesis depends on.

    Covers each source's ``doc_id`` and ``updated_at`` in prompt order (the
    order fixes the citation numbers), the model name, and the prompt version
    (a hash of the prompt template and response schema). ``save_to_db`` bumps
    ``updated_at`` on every upsert, so re-analysing a topic, switching models,
    or editing the prompt each invalidates the cached synthesis.
    """
    material = {
        "model": model_name,
        "prompt_version": prompt_version,
        "sources": [[doc.get("doc_id"), doc.get("updated_at")] for doc in sources],
    }
    encoded = json.dumps(material, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _load_cached_synthesis(db: Any, topic_key: str, input_hash: str) -> dict[str, Any] | None:
    try:
        entry = db.syntheses.find_one({"topic_key": topic_key, "input_hash": input_hash})
    except Exception as exc:  # a cache outage must not take the endpoint down
        logger.warning("Synthesis cache read failed: %s", exc)
        return None
    if not entry or not isinstance(entry.get("synthesis"), dict):
        return None
    return {
        **entry["synthesis"],
        "cached": True,
        "generated_at": _isoformat_utc(entry.get("generated_at")),
    }


def _store_synthesis(
    db: Any, topic_key: str, topic: str, input_hash: str, synthesis: dict[str, Any], now: datetime
) -> None:
    try:
        db.syntheses.update_one(
            {"topic_key": topic_key},
            {
                "$set": {
                    "topic": topic,
                    "input_hash": input_hash,
                    "synthesis": synthesis,
                    "generated_at": now,
                }
            },
            upsert=True,
        )
    except Exception as exc:
        logger.warning("Synthesis cache write failed: %s", exc)


def _load_latest_synthesis(db: Any, topic_key: str) -> dict[str, Any] | None:
    """The most recent cached synthesis for a topic, whatever inputs it was built from."""
    try:
        entry = db.syntheses.find_one({"topic_key": topic_key})
    except Exception as exc:
        logger.warning("Synthesis cache read failed: %s", exc)
        return None
    if not entry or not isinstance(entry.get("synthesis"), dict):
        return None
    return {**entry["synthesis"], "cached": True, "generated_at": _isoformat_utc(entry.get("generated_at"))}


def _build_synthesis(
    documents: list[dict[str, Any]], topic: str, db: Any, *, may_generate: bool = True
) -> dict[str, Any]:
    """Return the topic synthesis, from cache when its inputs are unchanged.

    On a miss the model is called over the newest abstracts and citations are
    resolved to documents. Only ``status == "ok"`` results are cached, so a
    missing key or an upstream failure is retried on the next request.

    ``may_generate`` is false for read-only credentials: generating calls the
    paid model API, so a public demo token must never trigger it. Those
    callers get the latest cached synthesis for the topic (``stale: true`` if
    its source papers have changed since), or ``status: "not_generated"``.
    """
    with_summary = [
        doc for doc in documents if isinstance(doc.get("summary"), str) and doc["summary"].strip()
    ]
    sources = sorted(with_summary, key=_published_sort_key, reverse=True)[:MAX_SYNTHESIS_SOURCES]
    topic_key = topic.casefold()
    input_hash = synthesis_input_hash(sources, config.AETOS_GEMINI_MODEL)

    cached = _load_cached_synthesis(db, topic_key, input_hash)
    if cached is not None:
        return {**cached, "stale": False}

    if not may_generate:
        latest = _load_latest_synthesis(db, topic_key)
        if latest is not None:
            return {**latest, "stale": True}
        return {
            **_empty_synthesis(
                "not_generated",
                len(sources),
                "No synthesis has been generated for this topic yet; running an analysis creates one.",
            ),
            "cached": False,
            "stale": False,
        }

    synthesis = get_gemini_topic_synthesis([doc["summary"] for doc in sources], topic)

    def _source_ref(ref: int) -> dict[str, Any]:
        doc = sources[ref - 1]
        return {
            "ref": ref,
            "doc_id": doc.get("doc_id"),
            "title": doc.get("title"),
            "source_url": doc.get("source_url"),
        }

    for key in ("emerging_signals", "unverified_signals"):
        resolved = []
        for item in synthesis.get(key) or []:
            refs = [r for r in item.get("sources", []) if isinstance(r, int) and 1 <= r <= len(sources)]
            resolved.append({**item, "sources": [_source_ref(r) for r in refs]})
        synthesis[key] = resolved

    synthesis["method"] = "model_generated"
    now = datetime.now(timezone.utc)
    now = now.replace(microsecond=now.microsecond // 1000 * 1000)  # BSON stores milliseconds
    if synthesis.get("status") == "ok":
        _store_synthesis(db, topic_key, topic, input_hash, synthesis, now)
    return {**synthesis, "cached": False, "stale": False, "generated_at": now.isoformat()}


def _topic_query(clean_topic: str, escaped_topic: str) -> dict[str, Any]:
    """Documents analyzed for this topic, or whose title/technologies mention it.

    The tag catches papers that were fetched for the topic but phrase it
    differently ("solid-state battery" for "solid state batteries"); the
    case-insensitive text match keeps older, untagged documents findable.
    """
    return {
        "$or": [
            {"analyzed_topics": clean_topic.lower()},
            {"title": {"$regex": escaped_topic, "$options": "i"}},
            {"technologies": {"$regex": escaped_topic, "$options": "i"}},
        ]
    }


def _isoformat_utc(value: Any) -> str | None:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def create_app(
    *,
    db: Any | None = None,
    config_override: dict[str, Any] | None = None,
) -> Flask:
    """Create the Flask app. Pass ``db`` to inject a database (tests use mongomock)."""
    app = Flask(__name__)

    app.config.update(
        AETOS_REQUIRE_AUTH=config.AETOS_REQUIRE_AUTH,
        AETOS_API_KEY=config.AETOS_API_KEY,
        AETOS_DEMO_TOKEN=config.AETOS_DEMO_TOKEN,
        AETOS_JWT_SECRET=config.AETOS_JWT_SECRET,
        AETOS_JWT_EXP_SECONDS=config.AETOS_JWT_EXP_SECONDS,
        ALLOWED_ORIGINS=list(config.ALLOWED_ORIGINS),
        AETOS_MAX_DOCUMENTS=config.AETOS_MAX_DOCUMENTS,
        AETOS_QUERY_LIMIT=config.AETOS_QUERY_LIMIT,
        SYNC_FALLBACK=config.SYNC_FALLBACK,
    )
    if config_override:
        app.config.update(config_override)

    if app.config["AETOS_REQUIRE_AUTH"] and not (
        app.config["AETOS_API_KEY"] or app.config["AETOS_DEMO_TOKEN"]
    ):
        logger.warning(
            "AETOS_REQUIRE_AUTH is on but neither AETOS_API_KEY nor AETOS_DEMO_TOKEN is set; "
            "every authenticated route will return 401."
        )

    CORS(
        app,
        resources={
            r"/api/*": {
                "origins": app.config["ALLOWED_ORIGINS"],
                "methods": ["GET", "POST", "OPTIONS"],
                "allow_headers": ["Content-Type", "Authorization", "X-API-Key", "X-Request-Id"],
                "expose_headers": ["X-Request-Id", "Location"],
            }
        },
    )

    if db is not None:
        target_db = db
    else:
        # MongoClient connects lazily, so creating the app does not need a live server.
        client = MongoClient(config.MONGO_URI, serverSelectionTimeoutMS=config.MONGO_TIMEOUT_MS)
        target_db = client.get_database(config.MONGO_DB_NAME)

    app.extensions["aetos_db"] = target_db

    @app.before_request
    def _attach_request_id() -> None:
        get_request_id()

    @app.after_request
    def _add_security_and_trace_headers(response: Response) -> Response:
        response.headers.setdefault("X-Request-Id", get_request_id())
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.errorhandler(AetosAPIError)
    def _handle_aetos_error(exc: AetosAPIError) -> tuple[Response, int]:
        return error_response(exc.error_type, exc.code, exc.message, exc.status_code, param=exc.param)

    @app.errorhandler(HTTPException)
    def _handle_http_exception(exc: HTTPException) -> tuple[Response, int]:
        status = exc.code or 500
        err_type = "invalid_request_error" if status < 500 else "api_error"
        return error_response(err_type, f"http_{status}", exc.description or exc.name, status)

    @app.errorhandler(Exception)
    def _handle_unexpected_exception(exc: Exception) -> tuple[Response, int]:
        logger.exception("Unhandled API exception: %s", exc)
        return error_response(
            "api_error",
            "internal_server_error",
            "An internal error occurred while processing the request.",
            500,
        )

    def get_docs_for_topic(topic: str) -> tuple[str, list[dict[str, Any]]]:
        """Validate and escape the topic, then query title and technologies."""
        clean_topic, escaped_topic = validate_and_sanitize_topic(topic)
        query = _topic_query(clean_topic, escaped_topic)
        limit = int(app.config["AETOS_QUERY_LIMIT"])
        cursor = target_db.documents.find(query).sort("published", -1).limit(limit)
        return clean_topic, _serialize_mongo_docs(list(cursor))

    # ------------------------------------------------------------------
    # Public endpoints
    # ------------------------------------------------------------------

    @app.route("/api/healthz", methods=["GET"])
    def healthz() -> tuple[Response, int]:
        return (
            jsonify(
                {
                    "status": "ok",
                    "service": "aetos-api",
                    "dependencies": {
                        "mongodb": _check_mongo_health(target_db),
                        "redis": "up" if worker.is_broker_available(timeout=0.25) else "down",
                    },
                    "auth_required": bool(app.config["AETOS_REQUIRE_AUTH"]),
                    "sync_fallback": bool(app.config["SYNC_FALLBACK"]),
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "request_id": get_request_id(),
                }
            ),
            200,
        )

    @app.route("/api/auth/token", methods=["POST"])
    def create_auth_token() -> tuple[Response, int]:
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            raise AetosAPIError("Request body must be a JSON object.", code="invalid_json_body")

        provided_key = request.headers.get("X-API-Key") or payload.get("api_key")
        if not verify_api_key(provided_key, app.config["AETOS_API_KEY"]):
            raise AuthError(
                "A valid API key is required (X-API-Key header or 'api_key' in the body).",
                code="invalid_api_key",
            )

        requested_scopes = payload.get("scopes")
        if requested_scopes is not None:
            if not isinstance(requested_scopes, list) or not all(
                isinstance(s, str) and s in config.ALL_SCOPES for s in requested_scopes
            ):
                raise AetosAPIError(
                    f"scopes must be a list drawn from {list(config.ALL_SCOPES)}.",
                    code="invalid_scopes",
                    param="scopes",
                )

        subject = str(payload.get("subject") or "aetos-client")[:64]
        token_data = issue_jwt_token(subject=subject, scopes=requested_scopes)
        token_data["request_id"] = get_request_id()
        return jsonify(token_data), 200

    # ------------------------------------------------------------------
    # Documents and jobs
    # ------------------------------------------------------------------

    @app.route("/api/documents/<topic>", methods=["GET"])
    @require_auth(config.SCOPE_READ_DOCUMENTS)
    def get_documents(topic: str) -> tuple[Response, int]:
        _, documents = get_docs_for_topic(topic)
        return jsonify(documents), 200

    @app.route("/api/topics", methods=["GET"])
    @require_auth(config.SCOPE_READ_DOCUMENTS)
    def list_topics() -> tuple[Response, int]:
        """Topics that have been analyzed and still match stored documents, newest first.

        ``document_count`` is what ``GET /api/documents/<topic>`` would return
        (capped at ``AETOS_QUERY_LIMIT``).
        """
        limit = int(app.config["AETOS_QUERY_LIMIT"])
        entries = target_db.topics.find({}).sort("last_analyzed_at", -1).limit(TOPICS_LIST_LIMIT)
        topics = []
        for entry in entries:
            try:
                clean_topic, escaped_topic = validate_and_sanitize_topic(str(entry.get("topic") or ""))
            except AetosAPIError:
                continue
            count = target_db.documents.count_documents(_topic_query(clean_topic, escaped_topic))
            if count:
                topics.append(
                    {
                        "topic": clean_topic,
                        "document_count": min(count, limit),
                        "last_analyzed_at": _isoformat_utc(entry.get("last_analyzed_at")),
                    }
                )
        return jsonify({"topics": topics, "request_id": get_request_id()}), 200

    @app.route("/api/analyze/<topic>", methods=["POST"])
    @require_auth(config.SCOPE_WRITE_ANALYZE)
    def analyze_topic(topic: str) -> tuple[Response, int]:
        clean_topic, _ = validate_and_sanitize_topic(topic)
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            raise AetosAPIError("Request body must be a JSON object.", code="invalid_json_body")

        max_docs = int(app.config["AETOS_MAX_DOCUMENTS"])
        # Default follows the deployment's cap (e.g. 10 on Vercel, where jobs run inline).
        num_documents = data.get("num_documents", min(20, max_docs))
        if (
            isinstance(num_documents, bool)
            or not isinstance(num_documents, int)
            or not 1 <= num_documents <= max_docs
        ):
            raise AetosAPIError(
                f"num_documents must be an integer between 1 and {max_docs}.",
                code="invalid_num_documents",
                param="num_documents",
            )

        try:
            dispatch = worker.dispatch_analysis_job(
                clean_topic,
                num_documents=num_documents,
                sync=bool(app.config["SYNC_FALLBACK"]),
                db=target_db if db is not None else None,
            )
        except worker.QueueUnavailableError as exc:
            raise AetosAPIError(
                f"{exc} Start Redis and a Celery worker, or set SYNC_FALLBACK=true for "
                "single-process development.",
                error_type="api_error",
                code="job_queue_unavailable",
                status_code=503,
            ) from exc

        status_url = f"/api/jobs/{dispatch['job_id']}"
        body = {
            "job_id": dispatch["job_id"],
            "status": dispatch["status"],
            "status_url": status_url,
            "mode": dispatch["mode"],
            "topic": clean_topic,
            "request_id": get_request_id(),
        }
        if dispatch["mode"] == "sync":
            body["result"] = dispatch.get("result")
            # Build the synthesis now, with the operator's credential, so the
            # read-only demo has one to show without ever calling the model.
            if (body["result"] or {}).get("analyzed"):
                try:
                    _, documents = get_docs_for_topic(clean_topic)
                    if documents:
                        _build_synthesis(documents, clean_topic, target_db, may_generate=True)
                except Exception as exc:  # the analysis itself succeeded; don't fail the request
                    logger.warning("Post-analysis synthesis failed for %r: %s", clean_topic, exc)
            return jsonify(body), 200

        response = jsonify(body)
        response.headers["Location"] = status_url
        return response, 202

    @app.route("/api/jobs/<job_id>", methods=["GET"])
    @require_auth(config.SCOPE_READ_DOCUMENTS)
    def get_job(job_id: str) -> tuple[Response, int]:
        clean_job_id = validate_job_id(job_id)
        try:
            status_payload = worker.get_job_status(clean_job_id)
        except worker.QueueUnavailableError as exc:
            raise AetosAPIError(
                str(exc), error_type="api_error", code="job_queue_unavailable", status_code=503
            ) from exc
        status_payload["request_id"] = get_request_id()
        return jsonify(status_payload), 200

    # ------------------------------------------------------------------
    # Analytics
    # ------------------------------------------------------------------

    @app.route("/api/analytics/synthesis/<topic>", methods=["GET"])
    @require_auth(config.SCOPE_READ_ANALYTICS)
    def get_synthesis_and_charts(topic: str) -> tuple[Response, int]:
        clean_topic, documents = get_docs_for_topic(topic)
        if not documents:
            return _not_found(clean_topic)

        df = pd.DataFrame(documents)
        body: dict[str, Any] = {
            "topic": clean_topic,
            "document_count": len(documents),
            "analytics": {
                "method": "deterministic",
                "s_curve": calculate_s_curve(df),
                "trl_progression": calculate_trl_progression(df),
                "convergence": find_technology_convergence(df),
                "notes": ANALYTICS_NOTES,
            },
            "request_id": get_request_id(),
        }

        include_synthesis = request.args.get("include_synthesis", "true").lower() != "false"
        if include_synthesis:
            may_generate = config.SCOPE_WRITE_ANALYZE in g.auth_context["scopes"]
            body["synthesis"] = _build_synthesis(
                documents, clean_topic, target_db, may_generate=may_generate
            )
        return jsonify(body), 200

    @app.route("/api/analytics/scurve/<topic>", methods=["GET"])
    @require_auth(config.SCOPE_READ_ANALYTICS)
    def get_scurve(topic: str) -> tuple[Response, int]:
        clean_topic, documents = get_docs_for_topic(topic)
        if not documents:
            return _not_found(clean_topic)
        return jsonify(calculate_s_curve(pd.DataFrame(documents))), 200

    @app.route("/api/analytics/convergence/<topic>", methods=["GET"])
    @require_auth(config.SCOPE_READ_ANALYTICS)
    def get_convergence(topic: str) -> tuple[Response, int]:
        clean_topic, documents = get_docs_for_topic(topic)
        if not documents:
            return _not_found(clean_topic)
        return jsonify(find_technology_convergence(pd.DataFrame(documents))), 200

    @app.route("/api/analytics/trl_progression/<topic>", methods=["GET"])
    @require_auth(config.SCOPE_READ_ANALYTICS)
    def get_trl_progression(topic: str) -> tuple[Response, int]:
        clean_topic, documents = get_docs_for_topic(topic)
        if not documents:
            return _not_found(clean_topic)
        return jsonify(calculate_trl_progression(pd.DataFrame(documents))), 200

    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    flask_app = create_app()
    flask_app.run(
        host=os.getenv("API_HOST", "127.0.0.1"),
        port=config.API_PORT,
        debug=os.getenv("FLASK_DEBUG", "false").lower() in {"1", "true", "yes"},
    )
