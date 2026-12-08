"""RecordKind (CORE_DESIGN §4.1)."""

from enum import StrEnum


class RecordKind(StrEnum):
    MASTER = "MASTER"
    CONFIG = "CONFIG"
    DOCUMENT = "DOCUMENT"
    ENTRY = "ENTRY"
    LOG = "LOG"
    PART = "PART"
    READ_MODEL = "READ_MODEL"
