"""Record root + RecordType registry (design F0.1). Throwaway models on a declarative base and a registry of
their own: the real RECORD_TYPES is never touched. Each rule is shown both ways (accepted / refused)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Boolean, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, configure_mappers, mapped_column, relationship

from app.platform.entities import Audited, Versioned
from app.platform.records import (Capability, Record, RecordType, finalize_record_types, pending_finalize, record_type_of,
                                  validate_record_types)
from app.platform.registry import Registry


def _fresh():
    """A declarative base and a record root of their own, per test."""
    class Base(DeclarativeBase):
        pass

    class R(Record):
        __record_registry__ = Registry("test record types")

    return Base, R


def test_a_record_registers_its_type_with_what_its_class_line_says():
    Base, R = _fresh()

    class Thing(R, Audited, Versioned, Base, record_type="pt.thing", label="Thing",
                read="pt.read", write="pt.write"):
        __tablename__ = "pt_rec_things"

    rt = R.__record_registry__.get("pt.thing")
    assert rt == RecordType(key="pt.thing", model=Thing, label="Thing", read="pt.read", write="pt.write",
                            parent=None, key_field="id", id_type="int", capabilities=rt.capabilities)
    assert Thing.__record_type__ is rt and record_type_of(Thing) is rt
    assert dict(rt.capabilities) == {}
    # The data mixins still work as before: columns and the version counter.
    assert {"id", "created_at", "updated_by", "version"} <= set(Thing.__mapper__.columns.keys())
    assert Thing.__mapper__.version_id_col is not None


@pytest.mark.parametrize("key", ["pt.thing", "sales.order_line", "mdm.org_unit2"])
def test_a_key_module_dot_name_is_accepted(key):
    Base, R = _fresh()

    class Thing(R, Base, record_type=key, label="T", read="pt.read"):
        __tablename__ = "pt_rec_t"
        id: Mapped[int] = mapped_column(primary_key=True)

    assert key in R.__record_registry__


@pytest.mark.parametrize("key", ["order", "Sales.order", "sales_orders", "sales.Order", "sales.order.line", "sales.", ".order", "sales.1x"])
def test_a_key_that_is_not_module_dot_name_is_refused(key):
    Base, R = _fresh()
    with pytest.raises(ValueError, match="is not '<module>.<name>'"):
        class Thing(R, Base, record_type=key, label="T", read="pt.read"):
            __tablename__ = "pt_rec_t"
            id: Mapped[int] = mapped_column(primary_key=True)
    assert key not in R.__record_registry__


def test_the_same_key_twice_is_refused():
    Base, R = _fresh()

    class One(R, Base, record_type="pt.thing", label="T", read="pt.read"):
        __tablename__ = "pt_rec_one"
        id: Mapped[int] = mapped_column(primary_key=True)

    with pytest.raises(ValueError, match="already registered"):
        class Two(R, Base, record_type="pt.thing", label="T", read="pt.read"):
            __tablename__ = "pt_rec_two"
            id: Mapped[int] = mapped_column(primary_key=True)
    assert R.__record_registry__.get("pt.thing").model is One


def test_a_record_type_without_label_or_read_permission_is_refused():
    Base, R = _fresh()
    with pytest.raises(ValueError, match="needs a label"):
        class A(R, Base, record_type="pt.a", read="pt.read"):
            __tablename__ = "pt_rec_a"
            id: Mapped[int] = mapped_column(primary_key=True)
    with pytest.raises(ValueError, match="needs a read permission"):
        class B(R, Base, record_type="pt.b", label="B"):
            __tablename__ = "pt_rec_b"
            id: Mapped[int] = mapped_column(primary_key=True)


def test_record_keywords_without_a_record_root_or_without_record_type_are_refused():
    Base, R = _fresh()
    with pytest.raises(TypeError, match="takes no keyword arguments|unexpected keyword"):  # Python itself
        class NoRoot(Audited, Base, record_type="pt.x", label="X", read="pt.read"):
            __tablename__ = "pt_rec_noroot"
    with pytest.raises(TypeError, match="without record_type"):
        class NoType(R, Base, label="X", read="pt.read"):
            __tablename__ = "pt_rec_notype"
            id: Mapped[int] = mapped_column(primary_key=True)
    # A class with no record keywords at all stays a plain model.
    class Plain(R, Base):
        __tablename__ = "pt_rec_plain"
        id: Mapped[int] = mapped_column(primary_key=True)
    assert record_type_of(Plain) is None and list(R.__record_registry__) == []


def test_a_record_type_must_be_mapped():
    Base, R = _fresh()
    with pytest.raises(TypeError, match="must be a mapped class"):
        class Loose(R, record_type="pt.loose", label="L", read="pt.read"):
            pass


def test_key_field_names_a_column_and_gives_the_id_type():
    Base, R = _fresh()

    class Item(R, Base, record_type="pt.item", label="Item", read="pt.read", key_field="code"):
        __tablename__ = "pt_rec_items"
        id: Mapped[int] = mapped_column(primary_key=True)
        code: Mapped[str] = mapped_column(String(50), unique=True)

    class Doc(R, Base, record_type="pt.doc", label="Doc", read="pt.read", key_field="uid"):
        __tablename__ = "pt_rec_docs"
        id: Mapped[int] = mapped_column(primary_key=True)
        uid: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))

    class Seat(R, Base, record_type="pt.seat", label="Seat", read="pt.read", key_field="number"):
        __tablename__ = "pt_rec_seats"
        id: Mapped[int] = mapped_column(primary_key=True)
        number: Mapped[int] = mapped_column(Integer, unique=True)

    reg = R.__record_registry__
    assert (reg.get("pt.item").key_field, reg.get("pt.item").id_type) == ("code", "str")
    assert reg.get("pt.doc").id_type == "uuid"
    assert (reg.get("pt.seat").key_field, reg.get("pt.seat").id_type) == ("number", "int")


@pytest.mark.parametrize("column", [Boolean, JSONB], ids=["boolean", "jsonb"])
def test_a_key_field_that_is_not_integer_text_or_uuid_is_refused(column):
    Base, R = _fresh()
    with pytest.raises(TypeError, match="must be an integer, text or uuid column"):
        class Thing(R, Base, record_type="pt.thing", label="T", read="pt.read", key_field="k"):
            __tablename__ = "pt_rec_badkey"
            id: Mapped[int] = mapped_column(primary_key=True)
            k = mapped_column(column)
    assert "pt.thing" not in R.__record_registry__


def test_a_key_field_that_is_not_a_column_is_refused():
    Base, R = _fresh()
    with pytest.raises(TypeError, match="key_field 'nope' is not a column"):
        class Item(R, Base, record_type="pt.item", label="Item", read="pt.read", key_field="nope"):
            __tablename__ = "pt_rec_items"
            id: Mapped[int] = mapped_column(primary_key=True)
    assert "pt.item" not in R.__record_registry__


def test_a_record_with_a_relationship_to_a_class_not_defined_yet_registers():
    """configure() runs before the other models exist: it must never configure the mappers."""
    Base, R = _fresh()

    class Head(R, Base, record_type="pt.head", label="Head", read="pt.read"):
        __tablename__ = "pt_rec_heads"
        id: Mapped[int] = mapped_column(primary_key=True)
        lines = relationship("LineDefinedLater")

    class LineDefinedLater(R, Base, record_type="pt.line", label="Line", read="pt.read", parent="pt.head"):
        __tablename__ = "pt_rec_lines"
        id: Mapped[int] = mapped_column(primary_key=True)
        head_id: Mapped[int] = mapped_column(ForeignKey("pt_rec_heads.id"))

    configure_mappers()
    assert R.__record_registry__.get("pt.line").parent == "pt.head"


def test_its_own_parent_is_refused():
    Base, R = _fresh()
    with pytest.raises(ValueError, match="its own parent"):
        class Loop(R, Base, record_type="pt.loop", label="L", read="pt.read", parent="pt.loop"):
            __tablename__ = "pt_rec_loop"
            id: Mapped[int] = mapped_column(primary_key=True)


# validate_record_types: what the module checks with its own permission keys.

def _rt(key, read="pt.read", write=None, parent=None):
    return RecordType(key=key, model=object, label=key, read=read, write=write, parent=parent)


def test_validate_accepts_known_permissions_and_existing_parents():
    types = [_rt("pt.head", write="pt.write"), _rt("pt.line", parent="pt.head"), _rt("pt.view")]
    assert validate_record_types(types, {"pt.read", "pt.write"}) == []


def test_validate_names_an_unknown_permission():
    problems = validate_record_types([_rt("pt.head", read="pt.read", write="pt.nope")], {"pt.read"})
    assert problems == ["pt.head: write permission 'pt.nope' is not a known permission"]
    problems = validate_record_types([_rt("pt.head", read="pt.typo")], {"pt.read"})
    assert problems == ["pt.head: read permission 'pt.typo' is not a known permission"]


def test_validate_names_a_missing_parent():
    assert validate_record_types([_rt("pt.line", parent="pt.ghost")], {"pt.read"}) == [
        "pt.line: parent 'pt.ghost' is not a record type"]


def test_validate_names_a_parent_cycle():
    types = [_rt("pt.a", parent="pt.b"), _rt("pt.b", parent="pt.a"), _rt("pt.c", parent="pt.a")]
    problems = validate_record_types(types, {"pt.read"})
    assert "pt.a: parent chain pt.a → pt.b → pt.a is a cycle" in problems
    assert "pt.b: parent chain pt.b → pt.a → pt.b is a cycle" in problems
    # pt.c only hangs off the cycle: it is reported for the cycle it reaches, never as its own.
    assert "pt.c: parent chain pt.c → pt.a → pt.b → pt.a is a cycle" in problems
    assert len(problems) == 3


# Capabilities: the hook F4 (Stateful, Workflowed) and F5 (Hierarchical) stand on.

def test_a_capability_takes_its_keywords_checks_columns_and_finalizes_after_mapping():
    Base, R = _fresh()
    calls = []

    class Flagged(Capability):
        capability = "flagged"
        kwargs = ("flag_field",)

        @classmethod
        def configure(cls, model, *, flag_field):
            if flag_field not in model.__mapper__.columns:
                raise TypeError(f"{model.__name__} has no column {flag_field!r}")
            calls.append(("configure", model.__name__))
            return flag_field

        @classmethod
        def finalize(cls, model, rt):
            calls.append(("finalize", model.__name__, sorted(model.__mapper__.relationships.keys())))

    class Head(R, Flagged, Base, record_type="pt.head", label="Head", read="pt.read", flag_field="flag"):
        __tablename__ = "pt_rec_cap_heads"
        id: Mapped[int] = mapped_column(primary_key=True)
        flag: Mapped[str] = mapped_column(String(10))
        lines = relationship("CapLine")

    class CapLine(Base):
        __tablename__ = "pt_rec_cap_lines"
        id: Mapped[int] = mapped_column(primary_key=True)
        head_id: Mapped[int] = mapped_column(ForeignKey("pt_rec_cap_heads.id"))

    assert Head.__record_type__.capabilities == {"flagged": "flag"}
    assert calls == [("configure", "Head")]
    configure_mappers()  # a configure pass alone finalizes nothing
    assert calls == [("configure", "Head")] and pending_finalize(R.__record_registry__) == ["pt.head"]
    finalize_record_types(R.__record_registry__)
    assert calls == [("configure", "Head"), ("finalize", "Head", ["lines"])]
    assert pending_finalize(R.__record_registry__) == []
    finalize_record_types(R.__record_registry__)  # once only
    assert len(calls) == 2


def test_a_failing_finalize_stays_pending_and_other_registries_are_left_alone():
    Base, R = _fresh()
    _Base2, R2 = _fresh()
    tries = []

    class Picky(Capability):
        capability = "picky"

        @classmethod
        def finalize(cls, model, rt):
            tries.append(model.__name__)
            if len(tries) == 1:
                raise RuntimeError("not yet")

    class Head(R, Picky, Base, record_type="pt.head", label="Head", read="pt.read"):
        __tablename__ = "pt_rec_picky"
        id: Mapped[int] = mapped_column(primary_key=True)

    finalize_record_types(R2.__record_registry__)  # another registry: Head is not touched
    assert tries == [] and pending_finalize(R.__record_registry__) == ["pt.head"]
    with pytest.raises(RuntimeError, match="not yet"):
        finalize_record_types(R.__record_registry__)
    assert pending_finalize(R.__record_registry__) == ["pt.head"]
    finalize_record_types(R.__record_registry__)
    assert tries == ["Head", "Head"] and pending_finalize(R.__record_registry__) == []


def test_a_capability_refuses_a_model_without_its_column():
    Base, R = _fresh()

    class Flagged(Capability):
        capability = "flagged"
        kwargs = ("flag_field",)

        @classmethod
        def configure(cls, model, *, flag_field):
            if flag_field not in model.__mapper__.columns:
                raise TypeError(f"{model.__name__} has no column {flag_field!r}")
            return flag_field

    with pytest.raises(TypeError, match="has no column 'flag'"):
        class Head(R, Flagged, Base, record_type="pt.head", label="Head", read="pt.read", flag_field="flag"):
            __tablename__ = "pt_rec_cap_nocol"
            id: Mapped[int] = mapped_column(primary_key=True)
    assert "pt.head" not in R.__record_registry__


def test_capability_keywords_without_record_type_are_refused():
    Base, R = _fresh()

    class Flagged(Capability):
        capability = "flagged"
        kwargs = ("flag_field",)

    with pytest.raises(TypeError, match="without record_type"):
        class Head(R, Flagged, Base, flag_field="flag"):
            __tablename__ = "pt_rec_cap_notype"
            id: Mapped[int] = mapped_column(primary_key=True)
