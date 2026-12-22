"""Moved to packages/assistant-query (uniops_assistant_query.doc_numbers), 2026-11-23.

This name stays importable and IS that module (a sys.modules alias, not a copy),
so existing imports keep working unchanged — including tests that monkeypatch
attributes on it or read its private helpers.
"""
import sys

from uniops_assistant_query import doc_numbers as _moved

sys.modules[__name__] = _moved