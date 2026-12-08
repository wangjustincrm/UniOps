"""Versioned (CORE_DESIGN §4.2): explicit compare with the client version, then version_id_col for the race."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Integer, text
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from platform_core.kernel import Conflict


class Versioned:
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"),
                                         info={"checks": (("version_positive", "{c} >= 1"),)})

    @declared_attr.directive
    def __mapper_args__(cls) -> dict[str, Any]:
        return {"version_id_col": cls.__table__.c.version}

    def check_version(self, client_version: int) -> None:
        """409 record.stale_version before any mutation."""
        if isinstance(client_version, bool) or not isinstance(client_version, int):
            raise TypeError("client_version must be int")
        if client_version != self.version:
            raise Conflict("record.stale_version")
