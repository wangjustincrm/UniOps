"""The app checks its record types before the first request (app/core/records.py, design F0.4)."""
from __future__ import annotations

import pytest

from app.core import records as record_declarations
from app.main import app, lifespan


def test_sales_record_types_pass_the_startup_check():
    record_declarations.check_record_types()


def test_a_broken_declaration_stops_the_check(monkeypatch):
    monkeypatch.setattr(record_declarations, "validate_record_types", lambda types, perms: ["sales.x: parent_key 'y' …"])
    with pytest.raises(RuntimeError, match="Sales record types: sales.x: parent_key"):
        record_declarations.check_record_types()


async def test_the_app_s_start_runs_the_check_first(monkeypatch):
    class Stop(Exception):
        pass

    def refuse():
        raise Stop

    monkeypatch.setattr(record_declarations, "check_record_types", refuse)
    with pytest.raises(Stop):
        async with lifespan(app):
            pass
