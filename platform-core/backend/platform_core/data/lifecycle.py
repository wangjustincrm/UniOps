"""Deactivatable (CORE_DESIGN §4.2, DSC §1.7): retire without delete; inactive rows stay readable by reference."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, true
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.kernel import Conflict

from .entity import actor_id_column, actor_kind_column, stamp_actor

if TYPE_CHECKING:
    from platform_core.records import UowView

DEACTIVATION_CHECK = "(active AND deactivated_at IS NULL) OR (NOT active AND deactivated_at IS NOT NULL)"


class Deactivatable:
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true(),
                                         info={"checks": (("deactivation", DEACTIVATION_CHECK),)})
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deactivated_by: Mapped[str | None] = actor_id_column()
    deactivated_by_kind: Mapped[str | None] = actor_kind_column(nullable=True, check="deactivated_by_kind")

    def deactivate(self, uow: "UowView") -> None:
        if not self.active:
            raise Conflict("record.not_active")
        self.active = False
        self.deactivated_at = uow.now
        self.deactivated_by, self.deactivated_by_kind = stamp_actor(uow.ctx.actor)

    def reactivate(self, uow: "UowView") -> None:
        if self.active:
            raise Conflict("record.already_active")
        self.active = True
        self.deactivated_at = None
        self.deactivated_by = self.deactivated_by_kind = None
