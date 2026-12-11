"""What a history row says about one field: hidden fields keep only that they changed; opted-out fields say nothing."""

from __future__ import annotations

from sqlalchemy import Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from platform_core.auditing.history import Capture, HistoryWriter


class _Base(DeclarativeBase):  # its own metadata: never part of a migration
    pass


class _Person(_Base):
    __tablename__ = "history_entries_person"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(40))
    phone: Mapped[str] = mapped_column(String(40), info={"sensitivity": "PERSONAL"})
    scratch: Mapped[str] = mapped_column(String(40), info={"history": False})


def _by_field(entries: list[dict]) -> dict[str, dict]:
    return {e["f"]: e for e in entries}


def test_a_hidden_field_records_only_that_it_changed() -> None:
    cap = Capture(obj=_Person(), op="update", old={"name": "A", "phone": "111"}, new={"name": "B", "phone": "222"})
    got = _by_field(HistoryWriter._entries(cap))
    assert got["name"]["o"] == "A" and got["name"]["n"] == "B"  # the admission: a normal field keeps both sides
    assert got["phone"] == {"f": "phone", "k": got["phone"]["k"], "c": True}
    assert "111" not in repr(got) and "222" not in repr(got)


def test_a_field_opted_out_of_history_is_not_recorded() -> None:
    cap = Capture(obj=_Person(), op="update", old={"name": "A", "scratch": "x"}, new={"name": "B", "scratch": "y"})
    got = _by_field(HistoryWriter._entries(cap))
    assert set(got) == {"name"}


def test_a_value_changed_and_changed_back_is_not_a_change() -> None:
    cap = Capture(obj=_Person(), op="update", old={"name": "A", "phone": "1"}, new={"name": "A", "phone": "1"})
    assert HistoryWriter._entries(cap) == []
