"""Helpers for revisions (phase-2 plan gap 1).

`refuse_if_rows`: a downgrade that drops tables refuses, changing nothing, while any of them holds a row (the rows
would be lost).

The mixin rule: when a base mixin's columns change (AuditedMixin, VersionedMixin, the audit-log mixins…), the base
ships a helper here that makes the change on one table, and each module that uses the mixin adds a one-line revision
to its own chain calling it for its tables. The base never alters a module's tables from its own chain.
"""
from __future__ import annotations

from collections.abc import Iterable

import sqlalchemy as sa
from alembic import op


class DowngradeRefused(RuntimeError):
    pass


def refuse_if_rows(tables: Iterable[str]) -> None:
    bind = op.get_bind()
    full = [t for t in tables if bind.execute(sa.text(f'SELECT EXISTS (SELECT 1 FROM "{t}")')).scalar()]
    if full:
        raise DowngradeRefused("downgrade refused, nothing was changed: rows in " + ", ".join(sorted(full)))


__all__ = ["DowngradeRefused", "refuse_if_rows"]
