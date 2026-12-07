"""L1 minimum (CORE_DESIGN §4.1): Criteria/Condition data, protocols, Record kwargs."""

from __future__ import annotations

import pytest

from platform_core.records import (MAX_CONDITIONS, AuditEntry, Condition, Criteria, Record, RecordKind, RecordRef,
                                   SessionHook, StatementFilter)


def test_condition_shapes_are_validated():
    assert Condition("x", "in", [1, 2]).value == (1, 2)
    assert Condition("d", "between", [1, 5]).value == (1, 5)
    assert Condition("d", "=", "{today}").value == "{today}"
    for bad in (lambda: Condition("x", "like", 1), lambda: Condition("x", "in", "abc"),
                lambda: Condition("x", "between", (1,)), lambda: Condition("x", "empty", None)):
        with pytest.raises(ValueError):
            bad()


def test_criteria_size_is_bounded_and_flattened():
    c = Criteria(all_of=(Condition("a", "=", 1),), any_of=(Criteria((Condition("b", "=", 2),)),))
    assert c.size() == 2 and [x.field for x in c.conditions()] == ["a", "b"]
    with pytest.raises(ValueError):
        Criteria(all_of=tuple(Condition("a", "=", i) for i in range(MAX_CONDITIONS + 1)))


def test_record_kwargs_are_collected_with_nested_capabilities():
    class Thing(Record, record_type="mod.thing", label="Thing", kind=RecordKind.MASTER, read="mod.read",
                append_only={"mutable": ("x",)}):
        pass

    spec = Thing.__record_spec__
    assert spec["key"] == "mod.thing" and spec["read"] == "mod.read" and spec["capabilities"] == {
        "append_only": {"mutable": ("x",)}}
    with pytest.raises(TypeError):
        class NoRead(Record, record_type="mod.x", label="X", kind=RecordKind.MASTER):  # type: ignore[call-arg]
            pass
    with pytest.raises(TypeError):
        class NoKey(Record, kind=RecordKind.MASTER, read="r"):  # module records give record_type
            pass
    with pytest.raises(TypeError):
        class Flat(Record, record_type="mod.y", label="Y", kind=RecordKind.MASTER, read="r", mutable=("x",)):
            pass


def test_protocols_and_data():
    class Hook:
        name, rank, consumes = "h", 60, ("events",)

        def before_flush(self, uow): ...
        def after_flush(self, uow): ...
        async def before_commit(self, uow): ...
        def after_commit(self, uow): ...
        def after_rollback(self, uow): ...

    class Flt:
        name = "f"

        def apply(self, stmt, uow, options):
            return stmt

    assert isinstance(Hook(), SessionHook) and isinstance(Flt(), StatementFilter)
    assert RecordRef("crm.contact", 5).id == "5"
    with pytest.raises(ValueError):
        RecordRef("contact", "1")
    assert AuditEntry("x.y", None, "success").safe == {}
