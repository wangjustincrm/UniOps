"""Key mixins (CORE_DESIGN §4.2). No base declares a primary key; each entity picks one."""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Identity, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from .entity import Entity


def uuid7() -> uuid.UUID:
    """RFC 9562 UUIDv7: 48-bit unix ms, version 7, 74 random bits."""
    ms = time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")
    value = ((ms & ((1 << 48) - 1)) << 80) | (0x7 << 76) | (((rand >> 62) & 0xFFF) << 64) | (0b10 << 62) \
        | (rand & ((1 << 62) - 1))
    return uuid.UUID(int=value)


class IntKey:
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)


class UuidKey:
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)


class PartitionedKey(Entity):
    """Month-partitioned evidence tables: primary key (id, created_at), because PostgreSQL requires the
    partition key in every unique constraint. id stays unique through its identity; by-id reads use id."""

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
