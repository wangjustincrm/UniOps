"""Moved to packages/assistant-query (uniops_assistant_query.plant_time), 2026-11-23.

This file was a byte-identical copy of epms-api's. It now IS the package module
(a sys.modules alias, not a copy), so main.py's refresh keeps the time zone the
assistant engine reads fresh, and existing imports keep working unchanged.
"""
import sys

from uniops_assistant_query import plant_time as _moved

sys.modules[__name__] = _moved