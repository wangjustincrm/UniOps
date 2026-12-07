"""make_base, NAMING and engine helpers (CORE_DESIGN §4.2, §4.1 Time model)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, MetaData
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.orm import relationship as _relationship

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def make_base() -> type[DeclarativeBase]:
    """One per application; tests make their own. datetime maps to timestamptz."""

    class Base(DeclarativeBase):
        metadata = MetaData(naming_convention=NAMING)
        type_annotation_map = {datetime: DateTime(timezone=True)}

    return Base


def relationship(*args: Any, lazy: str = "raise", **kw: Any) -> Any:
    """relationship() with lazy="raise" as the default: every load is explicit."""
    return _relationship(*args, lazy=lazy, **kw)


def make_engine(url: str, **kw: Any) -> AsyncEngine:
    """Every connection pins TimeZone=UTC."""
    connect_args = dict(kw.pop("connect_args", {}))
    settings = dict(connect_args.pop("server_settings", {}))
    settings["timezone"] = "UTC"
    connect_args["server_settings"] = settings
    return create_async_engine(url, connect_args=connect_args, **kw)


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker:
    return async_sessionmaker(engine, expire_on_commit=False)
