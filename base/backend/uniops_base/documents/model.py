"""A printed document as plain data (docs/design/record-pdf.md §4): what a service builds and a renderer draws. No
renderer is imported here, so a service, its tests and its builder never depend on one (DIP: the port is
documents/port.py, the ReportLab adapter documents/reportlab_renderer.py).

Every value is text the renderer draws as text: never markup, never a renderer's object.

    Document("Contact", "1042", facts=(("Status", "Active"),), blocks=(
        Cards((Card("Contact", name="Lena Park", lines=["lena@example.com"]),)),
        Section("Files"), Table((Col("Name", 4), Col("Size", 1, "RIGHT")), [["form.pdf", "12 KB"]])))
"""
from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

Cell = str | tuple[str, str] | None   # text, or (text, a small muted line under it)


@dataclass
class Company:
    name: str
    address: list[str]
    email: str | None = None
    phone: str | None = None
    logo: bytes | None = None   # PNG / JPEG; none → the name alone


@dataclass
class Card:
    """A boxed block: an address (name, lines, small print such as the location code) or, on
    the details card, label / value pairs."""
    label: str
    name: str | None = None
    lines: list[str] = field(default_factory=list)
    small: list[str] = field(default_factory=list)
    facts: list[tuple[str, str | None]] = field(default_factory=list)


@dataclass
class Col:
    header: str
    weight: float            # share of the page width
    align: str = "LEFT"      # LEFT / RIGHT / CENTER
    strong: bool = False     # amounts: bold, in the logo's blue


@dataclass(frozen=True)
class Section:
    title: str
    subtitle: str | None = None


@dataclass(frozen=True)
class Cards:
    cards: tuple[Card, ...]
    shade_last: bool = True


@dataclass(frozen=True)
class Table:
    cols: tuple[Col, ...]
    rows: tuple[tuple[Cell, ...], ...]
    subtotals: tuple[int, ...] = ()
    foot: tuple[Cell, ...] | None = None
    more: int = 0            # rows left out by the row cap: drawn as "... 12 more rows not printed"


@dataclass(frozen=True)
class Closing:
    """The end: notes on the left, the totals box on the right (its last row the one that counts)."""
    notes_title: str
    notes: tuple[str, ...]
    box: tuple[tuple[str, str], ...]
    lead: str | None = None


@dataclass(frozen=True)
class Note:
    text: str


@dataclass(frozen=True)
class Gap:
    mm: float = 5


Block = Section | Cards | Table | Closing | Note | Gap
THEMES = ("blue", "gold", "green", "grey", "teal")


@dataclass(frozen=True)
class Document:
    title: str                                   # "Contact": the header, the PDF's Title and Subject
    number: str                                  # "1042": the header and the footer
    facts: tuple[tuple[str, str | None], ...] = ()
    blocks: tuple[Block, ...] = ()
    theme: str = "blue"
    party: Card | None = None                    # the header's left side instead of the company (a buyer)
    company: Company | None = None               # None: the renderer's (the app's, bound at the composition root)

    def __post_init__(self) -> None:
        if self.theme not in THEMES:
            raise ValueError(f"document theme {self.theme!r}: one of {THEMES}")


def texts(doc: Document) -> Iterator[str]:
    """Every text the document holds (what the limits count, what a test searches for a value)."""
    yield doc.title
    yield doc.number
    for k, v in doc.facts:
        yield k
        if v:
            yield v
    if doc.party is not None:
        yield from _card(doc.party)
    for b in doc.blocks:
        if isinstance(b, Section):
            yield b.title
            if b.subtitle:
                yield b.subtitle
        elif isinstance(b, Cards):
            for c in b.cards:
                yield from _card(c)
        elif isinstance(b, Table):
            for c in b.cols:
                yield c.header
            for r in (*b.rows, *((b.foot,) if b.foot else ())):
                for v in r:
                    yield from _cell(v)
        elif isinstance(b, Closing):
            yield b.notes_title
            yield from b.notes
            for k, v in b.box:
                yield k
                yield v
            if b.lead:
                yield b.lead
        elif isinstance(b, Note):
            yield b.text


def _card(c: Card) -> Iterator[str]:
    yield c.label
    if c.name:
        yield c.name
    yield from c.lines
    yield from c.small
    for k, v in c.facts:
        yield k
        if v:
            yield v


def _cell(v: Cell) -> Iterator[str]:
    if isinstance(v, tuple):
        yield from v
    elif v:
        yield v


def table(cols: Sequence[Col], rows: Sequence[Sequence[Cell]], *, cap: int, foot: Sequence[Cell] | None = None
          ) -> Table:
    """A table of at most `cap` rows; the rest counted in `more` (said under the table)."""
    rows = [tuple(r) for r in rows]
    return Table(tuple(cols), tuple(rows[:cap]), foot=tuple(foot) if foot is not None else None,
                 more=max(0, len(rows) - cap))


__all__ = ["THEMES", "Block", "Card", "Cards", "Cell", "Closing", "Col", "Company", "Document", "Gap", "Note",
           "Section", "Table", "table", "texts"]
