"""The renderer port (docs/design/record-pdf.md §4.2, §7): what a service needs from whatever draws a document, and the
limits a document is held to before and while it is drawn. The composition root binds one renderer
(`use_renderer(ReportLabRenderer(...))`); tests bind `FakeRenderer`. Nothing here imports a renderer.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any, Protocol

from uniops_base.documents.model import Cards, Closing, Document, Note, Section, Table, texts

ELLIPSIS = "…"


@dataclass(frozen=True)
class RenderLimits:
    """What one document may be (§7). A module may lower any of them (RecordPrint.limits), never raise one."""
    rows_per_table: int = 500        # more: cut, and said under the table
    value_chars: int = 2000          # a longer value: cut with "…"
    blocks: int = 200                # refused before drawing
    rows: int = 2000                 # every table's rows together: refused before drawing
    chars: int = 200_000             # every value together: refused before drawing
    pages: int = 50                  # refused while drawing (the renderer stops at the next page)
    bytes: int = 10 * 1024 * 1024    # refused after drawing
    seconds: float = 20.0            # the answer waits this long, then 503 (the drawing itself cannot be stopped)
    wait: float = 5.0                # how long a print waits for a free drawing slot (printing.RENDER_SLOTS), then 503

    def within(self, ceiling: RenderLimits) -> list[str]:
        """The limits above `ceiling` (a module's declaration may only lower them)."""
        return [f.name for f in dataclasses.fields(self) if getattr(self, f.name) > getattr(ceiling, f.name)]


DEFAULT_LIMITS = RenderLimits()


@dataclass(frozen=True)
class Rendered:
    data: bytes
    pages: int


class DocumentTooLarge(Exception):
    """A document past one of its limits: `what` names it (blocks, rows, chars, pages, bytes)."""
    def __init__(self, what: str, limit: int, found: int | None = None) -> None:
        super().__init__(f"{what}: more than {limit}")
        self.what, self.limit, self.found = what, limit, found


class DocumentRenderer(Protocol):
    media_type: str      # "application/pdf"
    extension: str       # "pdf"
    name: str            # said in Health

    def render(self, doc: Document, *, limits: RenderLimits) -> Rendered:
        """Draws the document; past `limits.pages` it raises DocumentTooLarge("pages", …). Synchronous: the caller runs
        it in a worker thread."""
        ...

    def status(self) -> dict[str, Any]:
        """{"ok": bool, "says": str | None}: whether it can draw what it is given (a font for Chinese text)."""
        ...


_renderer: DocumentRenderer | None = None


def use_renderer(r: DocumentRenderer | None) -> None:
    global _renderer
    _renderer = r


def renderer() -> DocumentRenderer | None:
    return _renderer


# ── before drawing ─────────────────────────────────────────────────────────────

def _cut(s: str, n: int) -> str:
    return s if len(s) <= n else s[: max(0, n - 1)] + ELLIPSIS


def shape(doc: Document, limits: RenderLimits) -> Document:
    """The document as it will be drawn: each value at most `value_chars`, each table at most `rows_per_table` rows
    (the rest counted in `more`). Nothing is drawn yet."""
    n = limits.value_chars

    def cell(v: Any) -> Any:
        if isinstance(v, tuple):
            return tuple(_cut(x, n) if isinstance(x, str) else x for x in v)
        return _cut(v, n) if isinstance(v, str) else v

    def card(c: Any) -> Any:
        return dataclasses.replace(c, name=cell(c.name), lines=[cell(x) for x in c.lines],
                                   small=[cell(x) for x in c.small], facts=[(k, cell(v)) for k, v in c.facts])

    blocks = []
    for b in doc.blocks:
        if isinstance(b, Table):
            keep = b.rows[: limits.rows_per_table]
            b = dataclasses.replace(b, rows=tuple(tuple(cell(v) for v in r) for r in keep),
                                    foot=tuple(cell(v) for v in b.foot) if b.foot else b.foot,
                                    more=b.more + len(b.rows) - len(keep))
        elif isinstance(b, Cards):
            b = dataclasses.replace(b, cards=tuple(card(c) for c in b.cards))
        elif isinstance(b, Section):
            b = dataclasses.replace(b, title=cell(b.title), subtitle=cell(b.subtitle))
        elif isinstance(b, Note):
            b = Note(cell(b.text))
        elif isinstance(b, Closing):
            b = dataclasses.replace(b, notes=tuple(cell(x) for x in b.notes), lead=cell(b.lead),
                                    box=tuple((k, cell(v)) for k, v in b.box))
        blocks.append(b)
    return dataclasses.replace(doc, title=cell(doc.title), number=cell(doc.number),
                               facts=tuple((k, cell(v)) for k, v in doc.facts), blocks=tuple(blocks),
                               party=card(doc.party) if doc.party is not None else None)


def check(doc: Document, limits: RenderLimits) -> None:
    """Refuses a document past its blocks, rows or characters, before a thread starts drawing it."""
    if len(doc.blocks) > limits.blocks:
        raise DocumentTooLarge("blocks", limits.blocks, len(doc.blocks))
    rows = sum(len(b.rows) for b in doc.blocks if isinstance(b, Table))
    if rows > limits.rows:
        raise DocumentTooLarge("rows", limits.rows, rows)
    chars = sum(len(t) for t in texts(doc))
    if chars > limits.chars:
        raise DocumentTooLarge("chars", limits.chars, chars)


__all__ = ["DEFAULT_LIMITS", "DocumentRenderer", "DocumentTooLarge", "RenderLimits", "Rendered", "check", "renderer",
           "shape", "use_renderer"]
