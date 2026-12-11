"""PartOf (CORE_DESIGN §4.2): a PART write bumps its Versioned root once per flush (rank-30 hook)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Integer
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .versioned import Versioned


class HasLineNo:
    """A line's place in its document: given by the service, in the sequence the lines were added; a removed line
    leaves a gap, so a number a person has read never moves to another line while the document is edited."""

    line_no: Mapped[int] = mapped_column(Integer, nullable=False, info={"checks": (("line_no_positive", "{c} >= 1"),)})


class PartOf:
    """Class attribute: ``__part_of__ = PartOf(Root, "root_id")``; the root must be Versioned."""

    def __init__(self, root: type, fk: str):
        if not (isinstance(root, type) and issubclass(root, Versioned)):
            raise TypeError("PartOf root must be a Versioned record class")
        if not fk:
            raise ValueError("PartOf needs the foreign key attribute name")
        self.root = root
        self.fk = fk


def lines_of(line: str) -> Any:
    """The root's ``lines``: loaded only when asked for, in line sequence, and removed with the root."""
    return relationship(line, lazy="raise", order_by=f"{line}.line_no", cascade="all, delete-orphan", passive_deletes=True)
