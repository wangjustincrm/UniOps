"""``platform.app_registry``: which business modules' chains this database carries (DSC §3)."""

from __future__ import annotations

from sqlalchemy.orm import Mapped, mapped_column

from platform_core.data import Entity, HasCreationTime, NfcString, make_library_base

PlatformSchemaBase = make_library_base("platform")


class AppRegistry(HasCreationTime, Entity[str], PlatformSchemaBase):
    __tablename__ = "app_registry"
    app_key: Mapped[str] = mapped_column(NfcString(31, collation="C"), primary_key=True,
                                         info={"checks": (("{c}_format", "{c} ~ '^[a-z][a-z0-9_]{1,30}$'"),
                                                          ("{c}_nfc", "{c} IS NFC NORMALIZED"))})
