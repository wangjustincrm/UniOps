"""RecordKind (CORE_DESIGN §4.1)."""

from enum import StrEnum


class RecordKind(StrEnum):
    MASTER = "master"
    CONFIG = "config"
    DOCUMENT = "document"
    ENTRY = "entry"
    LOG = "log"
    PART = "part"
    READ_MODEL = "read_model"
