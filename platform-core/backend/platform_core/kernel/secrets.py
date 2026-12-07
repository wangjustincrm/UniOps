"""SecretRef (CORE_DESIGN §4.0, v10 C11): a named reference to a secret, resolved from env or a store."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from pydantic import SecretStr

from .errors import ConfigError

SecretStore = Callable[[str], str | None]


@dataclass(frozen=True)
class SecretRef:
    name: str  # the name is not secret; the value never appears in repr/str

    def __post_init__(self) -> None:
        if not self.name or not self.name.replace("_", "").isalnum():
            raise ValueError("SecretRef.name is an identifier such as PLATFORM_DATABASE_URL")

    def resolve(self, env: Mapping[str, str] | None = None, *, store: SecretStore | None = None) -> SecretStr:
        value = store(self.name) if store is not None else (os.environ if env is None else env).get(self.name)
        if not value:
            raise ConfigError("config.secret_missing", {"name": self.name})
        return SecretStr(value)

    def __str__(self) -> str:
        return f"SecretRef({self.name}=***)"
