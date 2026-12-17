"""Help texts on the server (phase 2 gap 15, ported with no business names): what a status, a reason or a word means,
in the words the user reads, kept in the module next to the rules it explains, and served once to the screens that
show them (a status badge's popover, a column's or a field's `term:<key>`).

A module declares its texts as sections — `HelpSection("statuses", READ, {"Waiting": Help("…", ("Send now",))})` —
and the application serves them: `help_router(HelpService.of(*sections), uow=…)` → `GET /help/texts`
{section: {label: {body}}}, only the sections this person may read (none: refused). A text is short (a popover, read
on a phone: MAX_BODY) and lists every button it names (`buttons`): `buttons_named` gives them to a test that checks
each is a real label on the screens.

No `from __future__ import annotations` here: help_router's `UoW` alias is a local, and FastAPI resolves a string
annotation against the module's globals only (`u` would become a required query parameter: 422)."""
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Annotated, Any, ClassVar

from fastapi import APIRouter, Depends

from uniops_base.authorization import authorize, may
from uniops_base.routes import Router

MAX_BODY = 320  # a popover, read on a phone: a few lines, never an article


@dataclass(frozen=True)
class Help:
    body: str
    buttons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.body.strip():
            raise ValueError("a help text has a body")
        if len(self.body) > MAX_BODY:
            raise ValueError(f"a help text is at most {MAX_BODY} characters ({len(self.body)}): {self.body[:40]!r}…")


@dataclass(frozen=True)
class HelpSection:
    """One kind of text (e.g. "statuses", "terms"), keyed by the label users read; `permission`: who may read it."""
    key: str
    permission: str
    texts: Mapping[str, Help] = field(default_factory=dict)


def check_sections(sections: Iterable[HelpSection]) -> tuple[HelpSection, ...]:
    out = tuple(sections)
    keys = [s.key for s in out]
    if len(set(keys)) != len(keys):
        raise ValueError(f"help sections named twice: {sorted({k for k in keys if keys.count(k) > 1})}")
    for s in out:
        for label, h in s.texts.items():
            if not isinstance(h, Help):
                raise TypeError(f"help {s.key}.{label}: not a Help")
    return out


def buttons_named(sections: Iterable[HelpSection]) -> dict[str, tuple[str, ...]]:
    """Every button a text names, by "section.label": for a test against the screens' real labels."""
    return {f"{s.key}.{label}": h.buttons for s in sections for label, h in s.texts.items() if h.buttons}


class HelpService:
    """The application's help texts. A subclass sets `sections` (or use `HelpService.of(...)`)."""
    sections: ClassVar[tuple[HelpSection, ...]] = ()

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        if "sections" in cls.__dict__:
            cls.sections = check_sections(cls.sections)

    @classmethod
    def of(cls, *sections: HelpSection) -> type["HelpService"]:
        return type("AppHelpService", (cls,), {"sections": sections})

    def __init__(self, uow: Any) -> None:
        self.uow = uow

    async def texts(self) -> dict[str, dict[str, dict[str, str]]]:
        """The sections this person may read; none of them: refused (as the first section's key, logged as any
        refusal is)."""
        out = {s.key: {label: {"body": h.body} for label, h in s.texts.items()}
               for s in self.sections if await may(self.uow, s.permission)}
        if not out and self.sections:
            await authorize(self.uow, self.sections[0].permission)
        return out


def help_router(service_cls: type[HelpService], *, uow: Callable[..., Any]) -> APIRouter:
    """`GET /help/texts`: read-only, every text this person may read in one answer (the screens cache it)."""
    r = Router(prefix="/help", tags=["help"])
    UoW = Annotated[Any, Depends(uow)]

    @r.get("/texts")
    async def texts(u: UoW) -> dict[str, dict[str, dict[str, str]]]:
        return await service_cls(u).texts()

    return r
