"""Error family (CORE_DESIGN §4.0): expected refusals with stable codes and primitive params."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from .values import _PRIMITIVES, Finding, Primitive


class PlatformError(Exception):
    """Base of every expected refusal. ``code`` never changes once released.

    ``params`` holds primitives only (never input values, driver text or secrets); Decimal and
    dates travel as str. The default status is 500: an unexpected platform condition.
    """

    status: int = 500

    def __init__(self, code: str, params: Mapping[str, Primitive] | None = None, *, status: int | None = None,
                 field: str | None = None):
        if not code or not isinstance(code, str):
            raise TypeError("PlatformError.code must be a non-empty str")
        params = dict(params or {})
        for key, value in params.items():
            if not isinstance(key, str) or not isinstance(value, _PRIMITIVES):
                raise TypeError(f"PlatformError param {key!r} must be a primitive (str, int, bool, None)")
        self.code = code
        self.params: Mapping[str, Primitive] = MappingProxyType(params)
        self.field = field  # the Python field name the refusal is about; the wire seam converts it (M1 §2.2)
        if status is not None:
            self.status = status
        super().__init__(code)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.code!r}, {dict(self.params)!r})"


class BusinessError(PlatformError):
    status = 422


class NotFound(PlatformError):
    status = 404


class PermissionDenied(PlatformError):
    status = 403


class Conflict(PlatformError):
    """Stale version, key reuse."""

    status = 409


class NeedsDecision(PlatformError):
    """Carries findings the caller must acknowledge (CONFIRM / REASON)."""

    status = 409

    def __init__(self, code: str, findings: tuple[Finding, ...], params: Mapping[str, Primitive] | None = None):
        super().__init__(code, params)
        self.findings = tuple(findings)


class ConfigError(PlatformError):
    """Startup configuration refusal (config.*)."""

    status = 500


FieldErrorItem = tuple[tuple[str | int, ...], str, Mapping[str, Primitive]]


class InvalidInput(BusinessError):
    """422 with field errors (contract §5.2): each ``(loc, code, params)``; ``loc`` in wire names, relative to the
    body, or starting with ``"$query"``. The code is the errors' shared code, else ``request.invalid``."""

    MAX = 50

    def __init__(self, errors: list[FieldErrorItem] | tuple[FieldErrorItem, ...]):
        errors = tuple(errors)[: self.MAX]
        codes = {code for _, code, _ in errors}
        super().__init__(codes.pop() if len(codes) == 1 else "request.invalid")
        self.errors = errors
