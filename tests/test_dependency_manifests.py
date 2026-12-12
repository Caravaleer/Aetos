"""Vercel installs from pyproject.toml; Docker and CI install requirements.txt. Keep them equal."""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_pyproject_dependencies_match_requirements_txt() -> None:
    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    requirements = {line.strip() for line in lines if line.strip() and not line.startswith(("#", "-"))}
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = set(pyproject["project"]["dependencies"])
    assert declared, "pyproject.toml must list runtime dependencies; Vercel installs only these"
    assert declared == requirements


def test_vercel_entrypoint_exposes_app() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    module, attr = pyproject["tool"]["vercel"]["entrypoint"].split(":")
    assert (ROOT / f"{module}.py").exists()
    assert attr == "app"
