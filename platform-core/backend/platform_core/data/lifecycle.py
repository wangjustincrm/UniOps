"""Deactivatable (CORE_DESIGN §4.2): retire without delete; inactive rows stay readable by reference."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, String, true
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.kernel import Conflict

if TYPE_CHECKING:
    from platform_core.records import UowView


class Deactivatable:
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deactivated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)

    def deactivate(self, uow: "UowView") -> None:
        if not self.active:
            raise Conflict("record.not_active")
        self.active = False
        self.deactivated_at = uow.now
        self.deactivated_by = uow.ctx.actor.id

    def reactivate(self, uow: "UowView") -> None:
        if self.active:
            raise Conflict("record.already_active")
        self.active = True
        self.deactivated_at = None
        self.deactivated_by = None
