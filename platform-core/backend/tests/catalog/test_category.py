"""PR 2: module `catalog`, Category on a database built from empty by the real migration chains (never
create_all): the session fixture runs `manage.py migrate`, and test_evidence's `migrate --check` proves the
models and the migrated schema do not differ (CLASS_STRUCTURE §4.2 tests 1–4 and 4a; DELIVERY_PLAN PR 2)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from modules.catalog.domain.entities import Category
from modules.catalog.seeds import CONSTRAINT_CODES
from platform_core.data import ConstraintCodes, UnitOfWorkFactory, default_data_hooks, make_sessionmaker
from platform_core.kernel import Conflict, PlatformError

from ..conftest import make_ctx

pytestmark = pytest.mark.db
CODES = ConstraintCodes(CONSTRAINT_CODES)


@pytest.fixture
async def cat(engine) -> UnitOfWorkFactory:
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE catalog.catalog_category"))
    return UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks())


async def create(cat, **values) -> SimpleNamespace:
    async with cat(make_ctx()) as uow:
        row = Category(**values)
        uow.session.add(row)
        await uow.commit()
        return SimpleNamespace(id=row.id)


async def load(cat, id_: uuid.UUID) -> SimpleNamespace:
    """A snapshot read inside its own UoW (rows are not used after their UoW closes)."""
    async with cat(make_ctx()) as uow:
        row = await uow.session.get(Category, id_)
        snap = SimpleNamespace(**{c.key: getattr(row, c.key) for c in Category.__table__.columns})
        snap.keys = row.get_keys()
        return snap


async def refused(cat, fn) -> PlatformError:
    """Runs fn(uow, session) in a UoW, expects an integrity error at commit, returns its translation."""
    with pytest.raises(IntegrityError) as exc:
        async with cat(make_ctx()) as uow:
            await fn(uow)
            await uow.commit()
    return CODES.translate(exc.value)


async def test_the_table_comes_from_the_migration_chain(engine):
    async with engine.connect() as conn:
        version = (await conn.execute(text("SELECT version_num FROM catalog.alembic_version"))).scalar_one()
        registered = (await conn.execute(text("SELECT app_key FROM platform.app_registry ORDER BY 1"))).scalars().all()
        indexdef = (await conn.execute(text(
            "SELECT indexdef FROM pg_indexes WHERE schemaname = 'catalog' AND indexname = 'uq_catalog_category_code'"
        ))).scalar_one()
    assert version == "c0001_catalog_category" and registered == ["catalog", "notes", "requests", "sales"]
    assert "UNIQUE" in indexdef and indexdef.endswith("WHERE active")


async def test_save_and_read_back(cat):
    row = await create(cat, code="FRUIT", name="Fruit")
    got = await load(cat, row.id)
    assert (got.code, got.name, got.active, got.version) == ("FRUIT", "Fruit", True, 1)
    assert got.id.version == 7 and got.keys == (row.id,)
    assert (got.created_by, got.created_by_kind, got.updated_at) == ("u1", "user", None)


async def test_name_is_stored_as_nfc(cat):
    row = await create(cat, code="CAFE", name="Café")
    assert (await load(cat, row.id)).name == "Café"


async def test_duplicate_active_code_is_409_on_the_code_field(cat):
    await create(cat, code="FRUIT", name="Fruit")

    async def dup(uow):
        uow.session.add(Category(code="FRUIT", name="Other"))
    err = await refused(cat, dup)
    assert isinstance(err, Conflict) and (err.code, err.field, err.status) == ("catalog.category.code_taken", "code", 409)


async def test_non_nfc_code_is_refused_by_the_check(engine, cat):
    with pytest.raises(IntegrityError, match="ck_catalog_category_code_nfc"):
        async with engine.begin() as conn:  # past NfcString on purpose: the database is the last line
            await conn.execute(text(
                "INSERT INTO catalog.catalog_category (id, code, name, created_at, created_by_kind) "
                "VALUES (gen_random_uuid(), :c, 'x', now(), 'system')"), {"c": "Café"})
    with pytest.raises(IntegrityError, match="ck_catalog_category_code_pattern"):
        async with engine.begin() as conn:
            await conn.execute(text(
                "INSERT INTO catalog.catalog_category (id, code, name, created_at, created_by_kind) "
                "VALUES (gen_random_uuid(), 'has space', 'x', now(), 'system')"))


async def test_deactivated_code_can_be_reused(cat):
    a = await create(cat, code="FRUIT", name="Fruit")
    async with cat(make_ctx()) as uow:
        (await uow.session.get(Category, a.id)).deactivate(uow)
        await uow.commit()
    b = await create(cat, code="FRUIT", name="Fruit, new")
    assert (await load(cat, b.id)).active and not (await load(cat, a.id)).active


async def test_reactivation_after_the_code_was_reused_is_refused(cat):
    """Owner's PR 2 test: "unique among active rows" holds over the whole life cycle."""
    a = await create(cat, code="FRUIT", name="Fruit")
    async with cat(make_ctx()) as uow:
        (await uow.session.get(Category, a.id)).deactivate(uow)
        await uow.commit()
    await create(cat, code="FRUIT", name="Fruit, new")

    async def reactivate_a(uow):
        (await uow.session.get(Category, a.id)).reactivate(uow)
    err = await refused(cat, reactivate_a)
    assert isinstance(err, Conflict) and (err.code, err.field) == ("catalog.category.code_taken", "code")
    again = await load(cat, a.id)
    assert again.active is False and again.deactivated_at is not None and again.version == 2


async def test_successor_reference(engine, cat):
    old = await create(cat, code="OLD", name="Old")
    new = await create(cat, code="NEW", name="New")
    async with cat(make_ctx()) as uow:
        (await uow.session.get(Category, old.id)).successor_id = new.id
        await uow.commit()
    assert (await load(cat, old.id)).successor_id == new.id

    async def dangling(uow):
        (await uow.session.get(Category, new.id)).successor_id = uuid.uuid4()
    err = await refused(cat, dangling)
    assert err.code == "db.constraint_unmapped"  # an FK refusal is a bug, never shown with driver text
    with pytest.raises(IntegrityError, match="fk_catalog_category_successor_id_catalog_category"):
        async with engine.begin() as conn:  # RESTRICT: a referenced row cannot go
            await conn.execute(text("DELETE FROM catalog.catalog_category WHERE id = :i"), {"i": new.id})


async def test_version_is_checked_explicitly_and_for_the_race(engine, cat):
    row = await create(cat, code="V", name="v")
    async with cat(make_ctx()) as uow:
        got = await uow.session.get(Category, row.id)
        with pytest.raises(Conflict, match="record.stale_version"):
            got.check_version(0)
    with pytest.raises(StaleDataError):
        async with cat(make_ctx()) as first:
            a = await first.session.get(Category, row.id)
            async with engine.begin() as other:  # another writer commits in between
                await other.execute(text("UPDATE catalog.catalog_category SET name = 'second', version = 2 "
                                         "WHERE id = :i"), {"i": row.id})
            a.name = "first"
            await first.commit()
    got = await load(cat, row.id)
    assert (got.name, got.version) == ("second", 2)


async def test_listing_by_code_uses_the_c_collation(cat):
    for code in ("b", "B", "a", "A"):
        await create(cat, code=code, name=code)
    async with cat(make_ctx()) as uow:
        codes = (await uow.session.scalars(select(Category.code).order_by(Category.code))).all()
    assert codes == ["A", "B", "a", "b"]  # byte order, independent of the database locale (DSC §1.10)
