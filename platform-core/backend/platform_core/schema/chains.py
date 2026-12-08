"""Migration chains: what alembic needs to know about each (M1 §2.9 minimal; DELIVERY_PLAN PR 2)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import MetaData

from platform_core.auditing import PlatformBase

from .models import PlatformSchemaBase

APP_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,30}$")


@dataclass(frozen=True)
class Chain:
    key: str                          # "platform" or the module key (= its schema)
    versions: Path                    # the chain's versions directory (env.py is shared)
    metadata: tuple[MetaData, ...]
    schemas: frozenset[str | None]    # schemas alembic compares (None = the default schema)
    version_table_schema: str | None  # where this chain's alembic_version lives

    @classmethod
    def for_module(cls, key: str, versions: Path, metadata: MetaData) -> "Chain":
        if not APP_KEY_RE.match(key) or key in ("platform", "public"):
            raise ValueError(f"base.schema_invalid: {key!r}")
        if metadata.schema != key:
            raise ValueError(f"chain.schema_mismatch: module {key!r} has metadata for schema {metadata.schema!r}")
        return cls(key, versions, (metadata,), frozenset({key}), key)


def platform_chain(versions: Path) -> Chain:
    return Chain("platform", versions, (PlatformBase.metadata, PlatformSchemaBase.metadata),
                 frozenset({None, "platform"}), None)
