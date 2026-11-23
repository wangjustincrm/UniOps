"""Moved to packages/assistant-query (uniops_assistant_query.engine), 2026-11-23.

This name stays importable and IS that module (a sys.modules alias, not a copy),
so existing imports keep working unchanged — including tests that monkeypatch
attributes on it or read its private helpers.
"""
import sys

import app.core.ontology  # noqa: F401  — installs the registry the engine reads
from uniops_assistant_query import engine as _moved

sys.modules[__name__] = _moved