"""RecordRef (CORE_DESIGN §4.1): a polymorphic pointer; the id is text on the wire."""

from dataclasses import dataclass


@dataclass(frozen=True)
class RecordRef:
    type: str
    id: str

    def __post_init__(self) -> None:
        if not self.type or "." not in self.type:
            raise ValueError("RecordRef.type is a record type key '<module>.<name>'")
        object.__setattr__(self, "id", str(self.id))
