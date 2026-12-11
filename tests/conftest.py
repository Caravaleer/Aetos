"""Shared fixtures. Tests run without network, Gemini, MongoDB or Redis.

MongoDB is replaced by ``mongomock`` and injected through ``create_app(db=...)``
and ``save_to_db(db=...)``. Environment variables that would change behaviour
are cleared before any project module is imported.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import mongomock
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Make config deterministic regardless of a developer's local .env file.
for _name in (
    "GEMINI_API_KEY",
    "AETOS_API_KEY",
    "AETOS_DEMO_TOKEN",
    "AETOS_JWT_SECRET",
    "AETOS_REQUIRE_AUTH",
    "SYNC_FALLBACK",
    "ALLOWED_ORIGINS",
):
    os.environ[_name] = ""
os.environ["CELERY_BROKER_URL"] = "redis://127.0.0.1:1/0"  # nothing listens on port 1


@pytest.fixture
def in_memory_db() -> Any:
    client = mongomock.MongoClient(tz_aware=True)
    return client["aetos_test"]


@pytest.fixture
def sample_documents() -> list[dict[str, Any]]:
    return [
        {
            "doc_id": "a" * 64,
            "id": "https://arxiv.org/abs/2101.00001",
            "source_url": "https://arxiv.org/abs/2101.00001",
            "title": "Satellite Quantum Cryptography with Photonic Repeaters",
            "summary": (
                "MIT researchers demonstrate satellite quantum cryptography using photonic "
                "repeaters and quantum key distribution over low Earth orbit optical links."
            ),
            "published": "2021-05-12",
            "authors": ["Alice Chen"],
            "source": "arxiv",
            "TRL": 3,
            "TRL_justification": "Laboratory proof-of-concept validation.",
            "strategic_summary": "Demonstrates orbital quantum key distribution feasibility.",
            "technologies": ["Quantum Cryptography", "Photonic Repeaters", "Quantum Key Distribution"],
            "key_relationships": [
                {
                    "subject": "Photonic Repeaters",
                    "relationship": "extend",
                    "object": "Quantum Key Distribution",
                }
            ],
            "country": "USA",
            "provider_company": "MIT",
            "funding_details": "DARPA",
            "grounding_score": 1.0,
            "guardrail_status": "verified",
        },
        {
            "doc_id": "b" * 64,
            "id": "https://arxiv.org/abs/2204.00002",
            "source_url": "https://arxiv.org/abs/2204.00002",
            "title": "Post-Quantum Cryptography Hardware Accelerators",
            "summary": (
                "IBM Research evaluates lattice-based post-quantum cryptography accelerators "
                "integrated with photonic repeaters for secure defense communications."
            ),
            "published": "2022-08-20",
            "authors": ["Bob Patel"],
            "source": "arxiv",
            "TRL": 5,
            "TRL_justification": "Validated in relevant operational hardware testbed.",
            "strategic_summary": "Hardware acceleration lowers latency for post-quantum encryption.",
            "technologies": ["Quantum Cryptography", "Photonic Repeaters", "Lattice Encryption"],
            "key_relationships": [],
            "country": "USA",
            "provider_company": "IBM Research",
            "funding_details": "NIST",
            "grounding_score": 0.95,
            "guardrail_status": "verified",
        },
        {
            "doc_id": "c" * 64,
            "id": "https://patents.google.com/patent/US20240001A1",
            "source_url": "https://patents.google.com/patent/US20240001A1",
            "title": "Field-Deployed Quantum Cryptography Key Exchange Module",
            "summary": (
                "Thales Alenia deploys ruggedized quantum cryptography key exchange modules "
                "using quantum key distribution across metropolitan fiber networks in France."
            ),
            "published": "2024-02-10",
            "authors": ["Claire Moreau"],
            "source": "google_patents",
            "TRL": 7,
            "TRL_justification": "System prototype demonstrated in operational environment.",
            "strategic_summary": "Operational metro-scale fiber quantum key distribution module.",
            "technologies": ["Quantum Cryptography", "Quantum Key Distribution", "Optical Fiber"],
            "key_relationships": [],
            "country": "France",
            "provider_company": "Thales Alenia",
            "funding_details": "ESA",
            "grounding_score": 0.9,
            "guardrail_status": "verified",
        },
    ]
