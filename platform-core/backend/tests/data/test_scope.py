"""Row scope (CORE_DESIGN §4.4; M1 §2.6 write-scope backstop, §2.7 get_for): which rows an actor reads and changes.

The policy here is a test one: an actor with role ``unit:N`` reads unit N; ``write`` and ``delete`` may be narrower.
Each refusal has its admission beside it, so "everyone is refused" cannot pass for "the rule works".
"""

from __future__ import annotations

import pytest
from sqlalchemy import select, text, update

from platform_core.data import (AllScope, AuditedAggregateRoot, Scoped, UnitOfWorkFactory, default_data_hooks, make_library_base,
                                make_sessionmaker, unscoped)
from platform_core.domain import Repository, data_filter
from platform_core.kernel import ConfigError, NotFound, PermissionDenied, PlatformError
from platform_core.wiring import ModuleDef, check_modules
from tests.conftest import make_ctx
from tests.models import ScopedDoc, ScopedLine, SoftThing


def units(uow) -> list[int]:
    return sorted(int(r.split(":")[1]) for r in uow.ctx.actor.roles if r.startswith("unit:"))


class UnitPolicy:
    """read: the actor's units; write / delete: the actor's units that are also in ``write`` / ``delete``."""

    def __init__(self, write: set[int] | None = None, delete: set[int] | None = None):
        self.write, self.delete = write, delete

    def builder(self, uow, model, action):
        allowed = units(uow)
        limit = {"write": self.write, "delete": self.delete}.get(action)
        if limit is not None:
            allowed = [u for u in allowed if u in limit]
        return lambda t: t.c.unit_id.in_(allowed)


class Grants:
    def __init__(self, *keys: str):
        self.keys = set(keys)
        self.refused: list[tuple[str, dict]] = []

    async def has(self, uow, key: str) -> bool:
        return key in self.keys

    async def denied(self, uow, action: str, safe) -> None:
        self.refused.append((action, dict(safe)))


def uows(engine, policy=None, *keys: str) -> UnitOfWorkFactory:
    return UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks(), scope_policy=policy or UnitPolicy(),
                             permissions=Grants(*keys))


V = 2  # every seeded document is at version 2: adding its line bumped it (a PART write changes its root)


async def seed(engine) -> dict[str, int]:
    """Two documents in unit 1 and one in unit 2, each with a line; written without any scope."""
    f = UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks(), scope_policy=AllScope())
    async with f(make_ctx()) as uow:
        docs = {"a1": ScopedDoc(unit_id=1, title="a1"), "b1": ScopedDoc(unit_id=1, title="b1"),
                "c2": ScopedDoc(unit_id=2, title="c2")}
        uow.session.add_all(docs.values())
        await uow.flush()
        uow.session.add_all([ScopedLine(doc_id=d.id, qty=1) for d in docs.values()])
        await uow.commit()
        return {k: d.id for k, d in docs.items()}


async def titles(uow) -> list[str]:
    return sorted((await uow.session.scalars(select(ScopedDoc.title))).all())


async def test_reads_see_only_the_actors_rows_and_a_hidden_row_is_not_found(engine):
    ids = await seed(engine)
    f = uows(engine)
    async with f(make_ctx("unit:1")) as uow:
        repo = Repository[ScopedDoc, int](uow)
        assert await titles(uow) == ["a1", "b1"]
        assert await repo.get_count(repo.query()) == 2
        assert await repo.find(ids["c2"]) is None
        with pytest.raises(NotFound) as hidden:
            await repo.get_for(ids["c2"], version=V)
        with pytest.raises(NotFound) as missing:
            await repo.get_for(10**9, version=V)
        assert (hidden.value.code, hidden.value.params) == (missing.value.code, missing.value.params)
        # a join reads through the scope too
        joined = (await uow.session.scalars(select(ScopedLine.doc_id).join(ScopedDoc, ScopedDoc.id == ScopedLine.doc_id))).all()
        assert sorted(joined) == sorted([ids["a1"], ids["b1"]])
    async with f(make_ctx("unit:1", "unit:2")) as uow:
        assert await titles(uow) == ["a1", "b1", "c2"]


async def test_lines_are_scoped_through_their_document(engine):
    ids = await seed(engine)
    async with uows(engine)(make_ctx("unit:2")) as uow:
        assert (await uow.session.scalars(select(ScopedLine.doc_id))).all() == [ids["c2"]]


async def test_a_row_written_outside_the_scope_is_refused_and_nothing_is_kept(engine):
    await seed(engine)
    f = uows(engine)
    async with f(make_ctx("unit:1")) as uow:
        uow.session.add(ScopedDoc(unit_id=2, title="sneaky"))
        with pytest.raises(PermissionDenied) as e:
            await uow.commit()
    assert e.value.code == "scope.write_out_of_scope"
    async with f(make_ctx("unit:1")) as uow:
        uow.session.add(ScopedDoc(unit_id=1, title="fine"))
        await uow.commit()
    async with f(make_ctx("unit:1", "unit:2")) as uow:
        assert await titles(uow) == ["a1", "b1", "c2", "fine"]


async def test_a_row_cannot_be_moved_out_of_the_scope_but_can_be_changed_inside_it(engine):
    ids = await seed(engine)
    f = uows(engine)
    async with f(make_ctx("unit:1")) as uow:
        doc = await Repository[ScopedDoc, int](uow).get_for(ids["a1"], version=V)
        doc.unit_id = 2
        with pytest.raises(PermissionDenied) as e:
            await uow.commit()
    assert e.value.code == "scope.write_out_of_scope"
    async with f(make_ctx("unit:1")) as uow:
        doc = await Repository[ScopedDoc, int](uow).get_for(ids["a1"], version=V)
        doc.title = "renamed"
        await uow.commit()
    async with f(make_ctx("unit:1")) as uow:
        assert await titles(uow) == ["b1", "renamed"]


async def test_a_readable_row_that_may_not_be_changed_is_403_not_404(engine):
    ids = await seed(engine)
    f = uows(engine, UnitPolicy(write={1}))
    async with f(make_ctx("unit:1", "unit:2")) as uow:
        repo = Repository[ScopedDoc, int](uow)
        assert (await repo.get_for(ids["c2"], "read", version=V)).title == "c2"
        with pytest.raises(PermissionDenied) as e:
            await repo.get_for(ids["c2"], version=V)
        assert e.value.code == "scope.action_denied"
        assert (await repo.get_for(ids["a1"], version=V)).title == "a1"


async def test_a_change_to_a_row_that_was_out_of_the_write_scope_is_refused_before_it_is_written(engine):
    """Pre-image: a row read without get_for (e.g. through a relationship) and changed is still checked."""
    ids = await seed(engine)
    f = uows(engine, UnitPolicy(write={1}))
    async with f(make_ctx("unit:1", "unit:2")) as uow:
        doc = (await uow.session.scalars(select(ScopedDoc).where(ScopedDoc.id == ids["c2"]))).one()
        doc.unit_id = 1  # would end inside the write scope, but it starts outside it
        with pytest.raises(PermissionDenied) as e:
            await uow.commit()
    assert e.value.code == "scope.write_out_of_scope"


async def test_a_line_of_a_document_outside_the_write_scope_is_refused(engine):
    ids = await seed(engine)
    f = uows(engine, UnitPolicy(write={1}))
    async with f(make_ctx("unit:1", "unit:2")) as uow:
        uow.session.add(ScopedLine(doc_id=ids["c2"], qty=5))
        with pytest.raises(PermissionDenied) as e:
            await uow.commit()
    assert e.value.code == "scope.write_out_of_scope"
    async with f(make_ctx("unit:1", "unit:2")) as uow:
        uow.session.add(ScopedLine(doc_id=ids["a1"], qty=5))
        await uow.commit()


async def test_a_bulk_update_changes_only_rows_in_the_scope(engine):
    await seed(engine)
    f = uows(engine)
    async with f(make_ctx("unit:1")) as uow:
        await uow.session.execute(update(ScopedDoc).values(title="bulk"))
        await uow.commit()
    async with f(make_ctx("unit:1", "unit:2")) as uow:
        assert await titles(uow) == ["bulk", "bulk", "c2"]


async def test_raw_sql_is_refused_in_a_scoped_unit_of_work_unless_marked(engine):
    await seed(engine)
    async with uows(engine)(make_ctx("unit:1")) as uow:
        with pytest.raises(PlatformError) as e:
            await uow.session.execute(text("SELECT title FROM scoped_doc"))
        assert e.value.code == "data.text_refused"
    async with uows(engine)(make_ctx("unit:1")) as uow:
        assert (await uow.session.execute(unscoped(text("SELECT 1"), "test: a setting"))).scalar() == 1


async def test_turning_the_read_scope_off_needs_a_permission_is_a_security_event_and_writes_stay_checked(engine):
    await seed(engine)
    async with uows(engine)(make_ctx("unit:1")) as uow:
        with pytest.raises(PermissionDenied):
            async with data_filter.disable(uow, Scoped, reason="support case", require="docs.all"):
                pass
    async with uows(engine, None, "docs.all")(make_ctx("unit:1")) as uow:
        async with data_filter.disable(uow, Scoped, reason="support case", require="docs.all"):
            assert await titles(uow) == ["a1", "b1", "c2"]
            uow.session.add(ScopedDoc(unit_id=2, title="still checked"))
            with pytest.raises(PermissionDenied) as e:
                await uow.flush()
                await uow.commit()
            assert e.value.code == "scope.write_out_of_scope"
        entry = uow.items["audit"][0]
    assert (entry.action, entry.result, entry.security_kind) == ("data_filter.disable", "success", "scope_bypass")


async def test_all_scope_is_every_row_for_every_action(engine):
    ids = await seed(engine)
    async with uows(engine, AllScope())(make_ctx()) as uow:
        assert await titles(uow) == ["a1", "b1", "c2"]
        doc = await Repository[ScopedDoc, int](uow).get_for(ids["c2"], version=V)
        doc.unit_id = 9
        await uow.commit()


async def test_a_unit_of_work_without_a_policy_refuses_every_scoped_read_and_write(engine):
    await seed(engine)
    f = UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks())
    async with f(make_ctx("unit:1")) as uow:
        with pytest.raises(PlatformError) as e:
            await uow.session.execute(select(ScopedDoc))
        assert e.value.code == "scope.policy_missing"
    async with f(make_ctx("unit:1")) as uow:
        uow.session.add(ScopedDoc(unit_id=1, title="x"))
        with pytest.raises(PlatformError) as e:
            await uow.commit()
        assert e.value.code == "scope.policy_missing"
    async with f(make_ctx("unit:1")) as uow:  # admission: other tables are read as usual
        assert (await uow.session.execute(select(SoftThing.id))).all() == []


def test_a_module_that_maps_a_scoped_record_must_name_its_policy():
    Base = make_library_base("scope_check")

    class Thing(AuditedAggregateRoot[int], Scoped, Base):
        __tablename__ = "thing"

    with pytest.raises(ConfigError) as e:
        check_modules([ModuleDef("m", base=Base)])
    assert e.value.code == "scope.policy_missing"
    check_modules([ModuleDef("m", base=Base, scope_policy=AllScope())])
    check_modules([ModuleDef("plain", base=make_library_base("scope_plain"))])


async def test_turning_the_read_scope_off_leaves_an_audit_row_and_a_security_event_in_the_same_commit(engine):
    from platform_core.auditing import AuditWriter
    await seed(engine)
    f = UnitOfWorkFactory(make_sessionmaker(engine), [*default_data_hooks(), AuditWriter()],
                          scope_policy=UnitPolicy(), permissions=Grants("docs.all"))
    async with f(make_ctx("unit:1", actor_id="u-support")) as uow:
        async with data_filter.disable(uow, Scoped, reason="support case 12", require="docs.all"):
            await titles(uow)
        await uow.commit()
    async with engine.connect() as conn:
        audit = (await conn.execute(text(
            "SELECT result, safe_meta->>'reason' FROM platform.audit_log WHERE action = 'data_filter.disable' "
            "AND actor_id = 'u-support'"))).all()
        event = (await conn.execute(text(
            "SELECT safe_meta->>'filters' FROM platform.security_event WHERE kind = 'scope_bypass' "
            "AND actor_id = 'u-support'"))).all()
    assert [tuple(r) for r in audit] == [("success", "support case 12")]
    assert [tuple(r) for r in event] == [("platform.scope",)]
