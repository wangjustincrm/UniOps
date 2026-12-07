"""Check -> Finding, Ack and bind_digest (CORE_DESIGN §4.2)."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from platform_core.kernel import Finding, Severity
from platform_core.records import UowView


class Check(Protocol):
    code: str

    async def __call__(self, uow: UowView, entity: Any, change: Mapping[str, Any]) -> Finding | None: ...


@dataclass(frozen=True)
class Ack:
    digests: frozenset[str] = field(default_factory=frozenset)
    reason: str | None = None


def bind_digest(f: Finding, *, target: str) -> str:
    """sha256(f.digest() + target); target = "<type>:<id>@<version>" or "req:<request hash>"."""
    if not target:
        raise ValueError("bind_digest needs a target")
    return hashlib.sha256((f.digest() + target).encode("utf-8")).hexdigest()


async def run_checks(checks: Iterable[Check], uow: UowView, entity: Any,
                     change: Mapping[str, Any]) -> tuple[Finding, ...]:
    out = []
    for check in checks:
        finding = await check(uow, entity, change)
        if finding is not None:
            out.append(finding)
    return tuple(out)


def unresolved(findings: Iterable[Finding], ack: Ack | None, *, target: str) -> tuple[Finding, ...]:
    """Findings still standing: BLOCK always; CONFIRM unless acked for this target; REASON unless acked
    with a reason; WARN never stands."""
    ack = ack or Ack()
    out = []
    for f in findings:
        if f.severity is Severity.WARN:
            continue
        if f.severity is Severity.BLOCK:
            out.append(f)
            continue
        acked = bind_digest(f, target=target) in ack.digests
        if not acked or (f.severity is Severity.REASON and not (ack.reason or "").strip()):
            out.append(f)
    return tuple(out)
