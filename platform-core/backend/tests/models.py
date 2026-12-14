"""Test-only record types on their own MetaData (CORE_DESIGN §4.2: tests make their own base)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.data import (AppendOnly, AuditedAggregateRoot, Deactivatable, Entity, FullAuditedAggregateRoot,
                                HasCreationTime, PartOf, Scoped, make_library_base, relationship)
from platform_core.records import FieldDef, FieldKind, Record, RecordKind

SpikeBase = make_library_base(None)  # public schema: the M0 spike tests address tables by bare name


class SpikeDoc(AuditedAggregateRoot[int], Deactivatable, SpikeBase):
    __tablename__ = "spike_doc"
    __table_args__ = (UniqueConstraint("title"), CheckConstraint("amount >= 0", name="amount_positive"))
    unit_id: Mapped[int] = mapped_column(Integer, index=True)
    title: Mapped[str] = mapped_column(String(100))
    amount: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=Decimal("0"))
    notes: Mapped[list["SpikeNote"]] = relationship("SpikeNote", back_populates="doc")
    lines: Mapped[list["SpikeLine"]] = relationship("SpikeLine")


class SpikeNote(HasCreationTime, Entity[int], SpikeBase):
    __tablename__ = "spike_note"
    doc_id: Mapped[int] = mapped_column(ForeignKey("spike_doc.id"), index=True)
    unit_id: Mapped[int] = mapped_column(Integer, index=True)
    body: Mapped[str] = mapped_column(String(200))
    doc: Mapped[SpikeDoc] = relationship(SpikeDoc, back_populates="notes")


class SpikeLine(HasCreationTime, Entity[int], SpikeBase):
    __tablename__ = "spike_line"
    doc_id: Mapped[int] = mapped_column(ForeignKey("spike_doc.id"), index=True)
    qty: Mapped[int] = mapped_column(Integer)


SpikeLine.__part_of__ = PartOf(SpikeDoc, "doc_id")


class SpikeEntry(Record, AppendOnly, HasCreationTime, Entity[int], SpikeBase, record_type="spike.entry", label="Entry",
                 kind=RecordKind.ENTRY, read="spike.read", append_only={"mutable": ("note",)}):
    __tablename__ = "spike_entry"
    amount: Mapped[int] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(100))


class UuidThing(HasCreationTime, Entity[uuid.UUID], SpikeBase):
    __tablename__ = "spike_uuid_thing"
    name: Mapped[str] = mapped_column(String(50))


class NaturalThing(HasCreationTime, Entity[str], SpikeBase):
    __tablename__ = "spike_natural_thing"
    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(50))


class SpikeEvent(HasCreationTime, Entity[int], SpikeBase):
    """Written by a test before_commit hook (round loop)."""

    __tablename__ = "spike_event"
    name: Mapped[str] = mapped_column(String(100))


class CritRow(Entity[int], SpikeBase):
    """Spike 2: one column per value kind, all nullable; amount is MONEY with its currency column."""

    __tablename__ = "spike_crit_row"
    i: Mapped[int | None] = mapped_column(Integer)
    d: Mapped[Decimal | None] = mapped_column(Numeric(19, 4))
    s: Mapped[str | None] = mapped_column(String(10))
    dt: Mapped[date | None] = mapped_column(Date)
    b: Mapped[bool | None] = mapped_column(Boolean)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(19, 4))
    currency: Mapped[str | None] = mapped_column(String(3))


CritRow.__fields__ = {
    "i": FieldDef("i", FieldKind.INT), "d": FieldDef("d", FieldKind.DECIMAL), "s": FieldDef("s", FieldKind.TEXT),
    "dt": FieldDef("dt", FieldKind.DATE), "b": FieldDef("b", FieldKind.BOOL),
    "amount": FieldDef("amount", FieldKind.MONEY, currency_field="currency"),
    "currency": FieldDef("currency", FieldKind.TEXT),
}

class ScopedDoc(AuditedAggregateRoot[int], Scoped, SpikeBase):
    """Row scope tests: rows belong to a unit; the test policies decide which units an actor reads and writes."""

    __tablename__ = "scoped_doc"
    unit_id: Mapped[int] = mapped_column(Integer, index=True)
    title: Mapped[str] = mapped_column(String(100))
    lines: Mapped[list["ScopedLine"]] = relationship("ScopedLine")


class ScopedLine(HasCreationTime, Entity[int], SpikeBase):
    __tablename__ = "scoped_line"
    doc_id: Mapped[int] = mapped_column(ForeignKey("scoped_doc.id"), index=True)
    qty: Mapped[int] = mapped_column(Integer)


ScopedLine.__part_of__ = PartOf(ScopedDoc, "doc_id")


class SoftThing(FullAuditedAggregateRoot[int], SpikeBase):
    __tablename__ = "soft_thing"
    name: Mapped[str] = mapped_column(String(50))


SCOPED_TABLES = ("spike_doc", "spike_note")
ALL_TABLES = ("scoped_line", "scoped_doc", "soft_thing", "spike_crit_row", "spike_event", "spike_note", "spike_line", "spike_entry", "spike_uuid_thing", "spike_natural_thing",
              "spike_doc")

__all__ = ["ScopedDoc", "ScopedLine", "SoftThing", "SpikeDoc", "SpikeNote", "SpikeLine", "SpikeEntry", "UuidThing", "NaturalThing", "SpikeEvent",
           "SpikeBase", "datetime", "uuid"]
