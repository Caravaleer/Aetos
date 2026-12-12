"""WSGI entrypoint for Vercel (and any WSGI server): exposes the Flask app as ``app``.

``main.py`` is the batch pipeline CLI, so the entrypoint is named explicitly in
pyproject.toml (``[tool.vercel] entrypoint``) rather than left to auto-detection.
"""

from api import create_app

app = create_app()
