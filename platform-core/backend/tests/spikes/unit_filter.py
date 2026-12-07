"""A test StatementFilter standing in for access.DataFilter (L4, build step B5b): rows are scoped by
``unit_id`` to the units named in the actor's roles ("unit:<id>")."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import Select
from sqlalchemy.orm import with_loader_criteria

from platform_core.data import is_integrity, is_unscoped, scope_statement
from platform_core.records import UowView

from ..models import SpikeDoc, SpikeNote

SCOPED = {"spike_doc": SpikeDoc, "spike_note": SpikeNote}


class UnitFilter:
    name = "test.unit_scope"

    def __init__(self) -> None:
        self.calls = 0

    def apply(self, stmt: Any, uow: UowView, options: Mapping[str, Any]) -> Any:
        assert not is_integrity(options), "the UoW never hands integrity reads to a filter"
        self.calls += 1
        if is_unscoped(options):
            return stmt
        units = tuple(sorted(int(r.split(":", 1)[1]) for r in uow.ctx.actor.roles if r.startswith("unit:")))

        def crit(frm: Any) -> Any:
            return frm.c.unit_id.in_(units)  # an empty tuple renders as an always-false IN

        if isinstance(stmt, Select) and stmt._propagate_attrs.get("compile_state_plugin") == "orm":
            # ORM loads the FROM inspection cannot see (joined eager loads) get loader criteria
            for model in SCOPED.values():
                stmt = stmt.options(with_loader_criteria(
                    model, lambda cls: cls.unit_id.in_(units), include_aliases=True))
        return scope_statement(stmt, {name: crit for name in SCOPED})
