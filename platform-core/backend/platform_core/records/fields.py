"""FieldKind, Sensitivity and FieldDef (CORE_DESIGN §4.1). M0 subset: no ListUse/FormUse, no fields_of (M1)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import Any


class FieldKind(StrEnum):
    """Wire values are the member names (contract §13: one vocabulary in Python, OpenAPI and the client)."""

    TEXT = "TEXT"
    LONGTEXT = "LONGTEXT"
    INT = "INT"
    DECIMAL = "DECIMAL"
    MONEY = "MONEY"
    QTY = "QTY"
    PERCENT = "PERCENT"
    DATE = "DATE"
    INSTANT = "INSTANT"
    LOCAL_DATETIME = "LOCAL_DATETIME"
    TIME = "TIME"
    BOOL = "BOOL"
    ENUM = "ENUM"
    CODE = "CODE"
    REF = "REF"
    TREE = "TREE"
    JSON = "JSON"
    FILE = "FILE"
    EMAIL = "EMAIL"
    PHONE = "PHONE"
    URL = "URL"


class Sensitivity(StrEnum):
    NORMAL = "NORMAL"
    PERSONAL = "PERSONAL"
    CONFIDENTIAL = "CONFIDENTIAL"
    SECRET = "SECRET"


@dataclass(frozen=True)
class FieldDef:
    name: str
    kind: FieldKind
    label_key: str | None = None
    help_key: str | None = None
    expr: Any = None
    ref: str | None = None
    enum: type[Enum] | None = None
    currency_field: str | None = None  # MONEY: the column holding the currency code
    unit_field: str | None = None
    zone_field: str | None = None  # TIME and LOCAL_DATETIME
    precision: tuple[int, int] | None = None
    access: bool = False
    sensitivity: Sensitivity = Sensitivity.NORMAL
    reveal: str | None = None
    history: bool = True
