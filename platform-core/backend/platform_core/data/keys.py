"""Key columns from TKey (M1 §2.4 KEY_COLUMNS, DSC §1.2), references to another module's key, and uuid7."""

from __future__ import annotations

import os
import time
import uuid
from typing import Any, Literal

from sqlalchemy import BigInteger, Identity, Uuid
from sqlalchemy.orm import mapped_column

from platform_core.records import FieldKind

from .columns import NfcString

JS_MAX = 9007199254740991  # 2^53 - 1: the largest integer a JSON number carries exactly


def uuid7() -> uuid.UUID:
    """RFC 9562 UUIDv7: 48-bit unix ms, version 7, 74 random bits."""
    ms = time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")
    value = ((ms & ((1 << 48) - 1)) << 80) | (0x7 << 76) | (((rand >> 62) & 0xFFF) << 64) | (0b10 << 62) \
        | (rand & ((1 << 62) - 1))
    return uuid.UUID(int=value)


def key_column(key_type: type, key_wire: Literal["number", "string"] = "number") -> Any:
    """The ``id`` column the data Base adds when a class declares no primary key."""
    if key_type is int:
        if key_wire == "number":
            return mapped_column(BigInteger, Identity(start=1, increment=1, maxvalue=JS_MAX, cycle=False),
                                 primary_key=True, sort_order=-100,
                                 info={"kind": FieldKind.INT,
                                       "checks": (("{c}_range", f"{{c}} BETWEEN 1 AND {JS_MAX}"),)})
        return mapped_column(BigInteger, Identity(start=1, increment=1, cycle=False), primary_key=True,
                             sort_order=-100, info={"kind": FieldKind.INT, "checks": (("{c}_range", "{c} >= 1"),)})
    if key_type is uuid.UUID:
        return mapped_column(Uuid, primary_key=True, default=uuid7, sort_order=-100, info={"kind": FieldKind.TEXT})
    if key_type is str:
        return mapped_column(NfcString(64, collation="C"), primary_key=True, sort_order=-100,
                             info={"kind": FieldKind.CODE, "checks": (("{c}_nfc", "{c} IS NFC NORMALIZED"),)})
    raise TypeError(f"no key column for {key_type!r}")


def ref_type_for(key_type: type) -> Any:
    """Column type of a reference to a key of ``key_type``."""
    if key_type is int:
        return BigInteger()
    if key_type is uuid.UUID:
        return Uuid()
    if key_type is str:
        return NfcString(64, collation="C")
    raise TypeError(f"no reference type for {key_type!r}")


def external_ref_column(target: str, key_type: type, *, nullable: bool = False, index: bool = True) -> Any:
    """REF to a record of ANOTHER module: the target's key, never an FK (CLASS_STRUCTURE §3, D0-1): a module's
    schema holds no constraint on another module's table. The key type is stated here because the target class is
    private to its module. The database therefore does not check that the record exists; referenced records are
    deactivated, never deleted. ``index=False`` when the column leads an index of its own."""
    if "." not in target:
        raise TypeError("ref.target_invalid: external_ref_column takes a record type key '<module>.<name>'")
    checks = ((("{c}_range", f"{{c}} BETWEEN 1 AND {JS_MAX}"),) if key_type is int else ())
    return mapped_column(ref_type_for(key_type), nullable=nullable, index=index,
                         info={"kind": FieldKind.REF, "ref": target, "external": True, "checks": checks})
