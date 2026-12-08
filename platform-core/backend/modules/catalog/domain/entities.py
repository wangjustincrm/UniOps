"""Category: an administrator-maintained flat list (DSC §1.2): surrogate uuid key, unique editable code,
deactivation instead of delete. References hold the id, so a corrected code never rewrites another row."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Mapped

from platform_core.data import AuditedAggregateRoot, Deactivatable, code_column, live_unique, make_base, ref_column, \
    text_column
from platform_core.records import RecordKind

from .. import SCHEMA
from ..contracts.permissions import MANAGE, READ

Base = make_base(SCHEMA)


class Category(AuditedAggregateRoot[UUID], Deactivatable, Base,
               record_type="catalog.category", kind=RecordKind.MASTER, title_field="name", read=READ, write=MANAGE):
    __tablename__ = "catalog_category"
    __table_args__ = (live_unique("code", name="uq_catalog_category_code"),)  # unique among active rows
    code: Mapped[str] = code_column(64, nullable=False)
    name: Mapped[str] = text_column(200, nullable=False)
    successor_id: Mapped[UUID | None] = ref_column("catalog.category", nullable=True)
