"""FieldKind, Sensitivity and FieldDef (CORE_DESIGN §4.1). M0 subset: no ListUse/FormUse, no fields_of (M1)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import Any


class FieldKind(StrEnum):
    TEXT = "text"
    LONGTEXT = "longtext"
    INT = "int"
    DECIMAL = "decimal"
    MONEY = "money"
    QTY = "qty"
    PERCENT = "percent"
    DATE = "date"
    INSTANT = "instant"
    LOCAL_DATETIME = "local_datetime"
    TIME = "time"
    BOOL = "bool"
    ENUM = "enum"
    REF = "ref"
    TREE = "tree"
    JSON = "json"
    FILE = "file"
    EMAIL = "email"
    PHONE = "phone"
    URL = "url"


class Sensitivity(StrEnum):
    NORMAL = "normal"
    PERSONAL = "personal"
    CONFIDENTIAL = "confidential"
    SECRET = "secret"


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
