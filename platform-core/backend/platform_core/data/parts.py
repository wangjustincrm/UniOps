"""PartOf (CORE_DESIGN §4.2): a PART write bumps its Versioned root once per flush (rank-30 hook)."""

from __future__ import annotations

from .versioned import Versioned


class PartOf:
    """Class attribute: ``__part_of__ = PartOf(Root, "root_id")``; the root must be Versioned."""

    def __init__(self, root: type, fk: str):
        if not (isinstance(root, type) and issubclass(root, Versioned)):
            raise TypeError("PartOf root must be a Versioned record class")
        if not fk:
            raise ValueError("PartOf needs the foreign key attribute name")
        self.root = root
        self.fk = fk
