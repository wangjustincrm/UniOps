"""A database older than the code refuses to start, naming what is missing (uniops_base/schema_check.py): create_all
never adds a column to a table that exists (review 12-17: a new column broke every sign-in of a running demo)."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from uniops_base.app import ModuleDef
from uniops_base.schema_check import SchemaOutOfDate
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_network_zones import IDENTITY, build

md = sa.MetaData()
sa.Table("schema_probe", md, sa.Column("id", sa.Integer, primary_key=True), sa.Column("name", sa.String(50)),
         sa.Column("added_later", sa.String(50)))
sa.Table("schema_probe_new", md, sa.Column("id", sa.Integer, primary_key=True))


async def test_a_missing_column_or_table_refuses_to_start_and_says_which(identity_tables, clean):  # noqa: F811
    app = build(modules=[IDENTITY, ModuleDef(name="probe", tables=md)])
    app.schema_advice = "Start the database from empty."
    async with app.engine.begin() as c:
        await c.execute(sa.text("DROP TABLE IF EXISTS schema_probe"))
        await c.execute(sa.text("DROP TABLE IF EXISTS schema_probe_new"))
        await c.execute(sa.text("CREATE TABLE schema_probe (id integer PRIMARY KEY, name varchar(50))"))
    try:
        api = app.create()
        with pytest.raises(SchemaOutOfDate) as e:  # deny: an older database
            async with api.router.lifespan_context(api):
                pass
        assert str(e.value) == ("this database is older than the code: missing schema_probe.added_later, "
                                "schema_probe_new. Start the database from empty.")
        app = build(modules=[IDENTITY, ModuleDef(name="probe", tables=md)])
        async with app.engine.begin() as c:
            await c.execute(sa.text("ALTER TABLE schema_probe ADD COLUMN added_later varchar(50)"))
            await c.execute(sa.text("CREATE TABLE schema_probe_new (id integer PRIMARY KEY)"))
        api = app.create()
        async with api.router.lifespan_context(api):  # admit: up to date
            pass
    finally:
        app = build()
        async with app.engine.begin() as c:
            await c.execute(sa.text("DROP TABLE IF EXISTS schema_probe"))
            await c.execute(sa.text("DROP TABLE IF EXISTS schema_probe_new"))
        await app.engine.dispose()


async def test_identity_s_tables_are_checked(identity_tables, clean):  # noqa: F811
    app = build()
    assert any("identity_users" in md.tables for md in app.schema_tables())
    await app.engine.dispose()


async def test_with_the_switch_on_a_module_whose_chain_never_ran_refuses_to_start(identity_tables, clean):  # noqa: F811
    """REQUIRE_VERSIONS (the default outside the base's tests): identity's tables are here (create_all) but its chain
    has no version table, so the application refuses, naming the chain."""
    from uniops_base import schema_check
    app = build(modules=[IDENTITY])
    app.schema_advice = "Run the migrations."
    api = app.create()
    schema_check.REQUIRE_VERSIONS = True
    try:
        async with app.engine.connect() as c:
            assert (await c.execute(sa.text("SELECT to_regclass('alembic_version_base')"))).scalar() is None
        with pytest.raises(SchemaOutOfDate, match=r"base: its migrations never ran \(no alembic_version_base\), "
                                                  r"code at base02_transition_rules\. Run the migrations\."):  # deny
            async with api.router.lifespan_context(api):
                pass
        schema_check.REQUIRE_VERSIONS = False
        api = app.create()
        async with api.router.lifespan_context(api):  # admit: the tests' switch off, the columns match
            pass
    finally:
        schema_check.REQUIRE_VERSIONS = False
        await app.engine.dispose()
