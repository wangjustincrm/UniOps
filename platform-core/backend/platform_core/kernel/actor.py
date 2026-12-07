"""Actor and ActorKind (CORE_DESIGN §4.0)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class ActorKind(StrEnum):
    USER = "user"
    SERVICE = "service"
    SYSTEM = "system"
    ANONYMOUS = "anonymous"  # public routes only: no id, no roles


@dataclass(frozen=True)
class Actor:
    id: str | None
    name: str
    kind: ActorKind
    roles: frozenset[str] = field(default_factory=frozenset)
    on_behalf_of: "Actor | None" = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "roles", frozenset(self.roles))
        if self.kind is ActorKind.ANONYMOUS:
            if self.id is not None or self.roles or self.on_behalf_of is not None:
                raise ValueError("an ANONYMOUS actor has no id, no roles and acts for nobody")
        elif not self.id:
            raise ValueError(f"a {self.kind.value} actor needs an id")

    @property
    def is_person(self) -> bool:
        """SYSTEM and SERVICE are never shown as users."""
        return self.kind is ActorKind.USER

    @classmethod
    def system(cls, name: str = "system") -> "Actor":
        return cls(id=f"system:{name}", name=name, kind=ActorKind.SYSTEM)

    @classmethod
    def anonymous(cls) -> "Actor":
        return cls(id=None, name="anonymous", kind=ActorKind.ANONYMOUS)
