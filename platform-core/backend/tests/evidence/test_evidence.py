"""Evidence tables (CORE_DESIGN §4.3, §4.2 PartitionedKey, §4.8 migrate): partitions, PK, trigger, CLI."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import pool, select, text
from sqlalchemy.exc import DBAPIError

from platform_core.auditing import (AuditLog, EVIDENCE_TABLES, LIST_PARTITIONS, PlatformBase, SecurityEvent, months_from, partition_ddl, partition_name, trigger_name, truncate_trigger_name)
from platform_core.data import make_engine
from platform_core.records import RecordKind

from ..conftest import BACKEND, db_url, make_ctx, run_manage


def test_partition_helpers():
    assert months_from(date(2026, 11, 15), 3) == [date(2026, 11, 1), date(2026, 12, 1), date(2027, 1, 1),
                                                  date(2027, 2, 1)]
    assert partition_name("audit_log", date(2027, 1, 1)) == "audit_log_y2027m01"
    assert "FROM ('2026-12-01 00:00:00+00') TO ('2027-01-01 00:00:00+00')" in partition_ddl("t", date(2026, 12, 1))


def test_models_are_platform_log_records():
    for model, read in ((AuditLog, "platform.audit.read"), (SecurityEvent, "platform.security.read")):
        spec = model.__record_spec__
        assert spec["kind"] is RecordKind.LOG and spec["read"] == read
        assert spec["key"] in ("platform.audit_log", "platform.security_event")
        assert [c.name for c in model.__table__.primary_key.columns] == ["id", "created_at"]
        assert model.__table__.dialect_options["postgresql"]["partition_by"] == "RANGE (created_at)"


async def test_tables_partitioned_with_composite_pk_and_partitions_ahead(engine):
    this_month = datetime.now(UTC).date()
    async with engine.connect() as conn:
        for table in EVIDENCE_TABLES:
            strategy = (await conn.execute(text(
                "SELECT partstrat::text FROM pg_partitioned_table WHERE partrelid = CAST(:t AS regclass)"), {"t": f"platform.{table}"})
            ).scalar()
            assert strategy == "r"
            pk = (await conn.execute(text(
                "SELECT array_agg(a.attname ORDER BY k.ord) FROM pg_index i "
                "CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord) "
                "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum "
                "WHERE i.indrelid = CAST(:t AS regclass) AND i.indisprimary"), {"t": f"platform.{table}"})).scalar()
            assert pk == ["id", "created_at"]
            parts = set((await conn.execute(text(LIST_PARTITIONS), {"table": table})).scalars())
            assert {partition_name(table, m) for m in months_from(this_month, 3)} <= parts


async def test_orm_insert_and_by_id_read(factory):
    async with factory(make_ctx()) as uow:
        row = AuditLog(actor_id="u1", actor_kind="user", correlation_id="c", origin="test",
                       action="x.create", result="success", safe_meta={"k": 1})
        sec = SecurityEvent(actor_id=None, actor_kind="anonymous", kind="login_failed", ip="10.1.2.3",
                            safe_meta={"prefix": "ab"})
        uow.session.add_all([row, sec])
        await uow.commit()
        assert row.id is not None and row.created_at == uow.now
    async with factory(make_ctx()) as uow:
        got = (await uow.session.scalars(select(AuditLog).where(AuditLog.id == row.id))).one()
        assert got.action == "x.create"


async def test_trigger_refuses_update_and_unflagged_delete(engine, factory):
    async with factory(make_ctx()) as uow:
        uow.session.add(AuditLog(actor_id="u1", actor_kind="user", correlation_id="c",
                                 origin="test", action="trigger.probe", result="success"))
        await uow.commit()
    for stmt in ("UPDATE platform.audit_log SET action = 'tampered' WHERE action = 'trigger.probe'",
                 "DELETE FROM platform.audit_log WHERE action = 'trigger.probe'"):
        with pytest.raises(DBAPIError) as e:
            async with engine.begin() as conn:
                await conn.execute(text(stmt))
        assert "evidence." in str(e.value.orig)
    async with engine.begin() as conn:  # the retention job's purge flag
        await conn.execute(text("SET LOCAL platform.purge = 'on'"))
        n = (await conn.execute(text("DELETE FROM platform.audit_log WHERE action = 'trigger.probe'"))).rowcount
    assert n == 1


async def test_trigger_reaches_every_partition(engine):
    async with engine.connect() as conn:
        n = (await conn.execute(text(
            "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "WHERE c.relname LIKE 'audit_log_y%' AND t.tgname = 'audit_log_append_only'"))).scalar()
        parts = (await conn.execute(text(LIST_PARTITIONS), {"table": "audit_log"})).all()
    assert n == len(parts) >= 4


async def test_migrate_partitions_extends_ahead(engine):
    proc = run_manage("migrate", "--partitions", "6")
    assert proc.returncode == 0, proc.stderr
    async with engine.connect() as conn:
        for table in EVIDENCE_TABLES:
            parts = set((await conn.execute(text(LIST_PARTITIONS), {"table": table})).scalars())
            assert {partition_name(table, m) for m in months_from(datetime.now(UTC).date(), 6)} <= parts


async def _admin(sql: str) -> None:
    eng = make_engine(os.environ["PLATFORM_TEST_ADMIN_URL"], poolclass=pool.NullPool,
                      isolation_level="AUTOCOMMIT")
    async with eng.connect() as conn:
        await conn.execute(text(sql))
    await eng.dispose()


async def test_migrate_check_on_an_empty_database():
    name = f"pcore_check_{uuid.uuid4().hex[:8]}"
    await _admin(f"CREATE DATABASE {name}")
    try:
        url = db_url().rsplit("/", 1)[0] + "/" + name
        proc = run_manage("migrate", "--check", url=url)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "migrate --check: OK alembic check (no autogenerate difference)" in proc.stdout
        assert "migrate --check: OK downgrade newest revision" in proc.stdout
        assert "migrate --check: PASSED at heads platform=0005_change_set, catalog=c0001_catalog_category, " \
            "notes=n0001_category_note, requests=r0003_request_return, sales=s0001_customer_order" in proc.stdout
        again = run_manage("migrate", "--check", url=url)  # refuses a database that is not empty
        assert again.returncode == 2 and "not empty" in again.stdout
        # negative control: the same `alembic check` reports drift when the schema lacks an index
        eng = make_engine(url, poolclass=pool.NullPool)
        async with eng.begin() as conn:
            await conn.execute(text("DROP INDEX platform.ix_audit_log_action_actor"))
        await eng.dispose()
        drift = subprocess.run([sys.executable, "-c", "import os, manage; from alembic import command; "
                                "command.check(manage.alembic_config(os.environ['PLATFORM_DATABASE_URL']))"],
                               cwd=BACKEND, env={**os.environ, "PLATFORM_DATABASE_URL": url},
                               capture_output=True, text=True, timeout=120)
        assert drift.returncode != 0 and "ix_audit_log_action_actor" in drift.stdout + drift.stderr
        # negative controls for the two checks `alembic check` cannot do: CHECK constraints and partition runway
        assert "check constraints match MetaData" in proc.stdout
        eng = make_engine(url, poolclass=pool.NullPool)
        months = months_from(datetime.now(UTC).date(), 3)
        async with eng.begin() as conn:
            await conn.execute(text("ALTER TABLE platform.audit_log DROP CONSTRAINT ck_audit_log_result"))
            for m in months[2:]:
                await conn.execute(text(f"DROP TABLE platform.{partition_name('security_event', m)}"))
        await eng.dispose()
        probe = subprocess.run([sys.executable, "-c", "import os, manage; u = os.environ['PLATFORM_DATABASE_URL']; "
                                "print(manage.check_constraint_problems(u)); "
                                "print(manage.readiness(u))"],
                               cwd=BACKEND, env={**os.environ, "PLATFORM_DATABASE_URL": url},
                               capture_output=True, text=True, timeout=120)
        assert probe.returncode == 0, probe.stderr
        assert "schema.check_missing: platform.audit_log.ck_audit_log_result" in probe.stdout
        assert "evidence.partitions_low: security_event" in probe.stdout
        assert "evidence.partitions_low: audit_log" not in probe.stdout  # positive control
    finally:
        await _admin(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


async def test_a_fresh_database_puts_every_evidence_object_in_schema_platform():
    """PR 3a (owner): 0001 creates schema `platform` before any table; on an empty database every table,
    partition, trigger, the guard function and the version table land there, and nothing lands in public."""
    name = f"pcore_fresh_{uuid.uuid4().hex[:8]}"
    await _admin(f"CREATE DATABASE {name}")
    try:
        url = db_url().rsplit("/", 1)[0] + "/" + name
        proc = run_manage("migrate", url=url)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        eng = make_engine(url, poolclass=pool.NullPool)
        async with eng.connect() as conn:
            async def rows(sql, **p):
                return (await conn.execute(text(sql), p)).all()
            public = await rows("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                                "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'i', 'S', 'v')")
            assert public == []
            for table in EVIDENCE_TABLES:
                kind = await rows("SELECT c.relkind::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                                  "WHERE n.nspname = 'platform' AND c.relname = :t", t=table)
                assert kind == [("p",)]
                parts = [r[0] for r in await rows(LIST_PARTITIONS, table=table)]
                assert {partition_name(table, m) for m in months_from(datetime.now(UTC).date(), 3)} <= set(parts)
                for part in [table, *parts]:  # append-only row trigger (cloned) and TRUNCATE guard on each
                    names = {r[0] for r in await rows(
                        "SELECT t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'platform' "
                        "AND c.relname = :r AND NOT t.tgisinternal", r=part)}
                    assert {trigger_name(table), truncate_trigger_name(part)} <= names, part
            fn = await rows("SELECT n.nspname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                            "WHERE p.proname = 'evidence_guard'")
            assert fn == [("platform",)]
            versions = await rows("SELECT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                                  "WHERE c.relname = 'alembic_version' ORDER BY 1")
            assert versions == [("catalog",), ("notes",), ("platform",), ("requests",), ("sales",)]
        await eng.dispose()
    finally:
        await _admin(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def test_alembic_target_is_the_platform_metadata():
    assert {t.name for t in PlatformBase.metadata.tables.values()} >= set(EVIDENCE_TABLES)
    assert all(t.schema == "platform" for t in PlatformBase.metadata.tables.values())
