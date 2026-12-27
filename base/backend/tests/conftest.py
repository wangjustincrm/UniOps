"""Fixtures for the base's tests: their own tables on their own MetaData (`pt_` prefix), created in a disposable
test database (scripts/test.sh). They
stand in for the business tables, which the platform never names."""
from __future__ import annotations

import os
import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Numeric, String
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base.db import CONNECT_ARGS, SESSION_OPTIONS
from uniops_base.security_log import SecurityLogRecordMixin
from uniops_base.table_settings import TableSettingsMixin
from uniops_base.audit import AuditRecordMixin, AuditTrail
from uniops_base.entities import Audited, CreationAudited, Deactivatable, Entity, SoftDeletable, Versioned
from uniops_base.jobs import RunRecordMixin
from uniops_base.outbox import OutboxRecordMixin
from uniops_base.query import FilterRule
from uniops_base.repository import Repository, parse_bool
from uniops_base.resource import Resource
from uniops_base.services import CrudService
from uniops_base.settings_registry import SettingRecordMixin
from uniops_base.uow import UnitOfWorkFactory

from uniops_base import data_filter as _data_filter
from tests import root_locks

root_locks.install()

# The data filter's no-context mode: WARN as in Sales' production unless BASE_TEST_DATA_SCOPE says refuse / allow.
_data_filter.MISSING.mode = {"refuse": _data_filter.REFUSE, "allow": _data_filter.ALLOW}.get(
    os.getenv("BASE_TEST_DATA_SCOPE", "").lower(), _data_filter.WARN)
# A restricted record table read through Core (no criterion reaches it): always refused in the tests.
_data_filter.CORE_BYPASS.mode = _data_filter.REFUSE
# The tests make their tables with create_all: a chain without its version table is checked by its columns only
# (test_migrations turns it back on to prove the refusal).
from uniops_base import schema_check as _schema_check  # noqa: E402
_schema_check.REQUIRE_VERSIONS = False

# A disposable database only (scripts/test.sh): the schema is dropped below, so a name not ending in _test is refused.
ASYNC_URL = os.environ.get("BASE_TEST_DATABASE_URL", "")
SYNC_URL = ASYNC_URL.replace("+asyncpg", "+psycopg2")
if not ASYNC_URL.rsplit("/", 1)[-1].endswith("_test"):
    raise RuntimeError("BASE_TEST_DATABASE_URL must name a disposable *_test database (run scripts/test.sh)")


@pytest.fixture(autouse=True)
def _parts_written_under_their_root_s_lock():
    """Also where a job swallowed the refusal (isolated)."""
    root_locks.violations.clear()
    yield
    assert root_locks.violations == []


# The process-wide ports (D5): whatever a test installs — a scope policy, a security sink, an audit store, a scanner,
# a principal-status provider, a clock — is put back after it, so no test runs on the last one's choice.
@pytest.fixture(autouse=True)
def _ports_put_back():
    from uniops_base import clock as _clock, data_filter as _df, principal as _principal, security as _security
    from uniops_base import deletion as _deletion
    from uniops_base.auditing import store as _store
    from uniops_base.options import ClockOptions, options
    from uniops_base.record_files import service as _files
    saved = (_df.scope_policy(), _security.current_sink(), _store.current_store(), _files.scanner(),
             _principal.current_principal_status(), options(ClockOptions).provider, _deletion.references())
    yield
    policy, sink, store, scanner, status, clk, refs = saved
    _df.use_scope_policy(policy)
    _security.use_sink(sink)
    _store.use_store(store)
    _files.use_scanner(scanner)
    _principal.use_principal_status(status)
    _clock.use_clock(clk)
    _deletion.use_references(refs)


@pytest.fixture(scope="session")
def migrated_db():
    eng = sa.create_engine(SYNC_URL, isolation_level="AUTOCOMMIT")
    with eng.connect() as conn:
        conn.execute(sa.text("DROP SCHEMA public CASCADE"))
        conn.execute(sa.text("CREATE SCHEMA public"))
    eng.dispose()
    return ASYNC_URL


@pytest_asyncio.fixture
async def db_engine(migrated_db):
    engine = create_async_engine(migrated_db, echo=False, connect_args=CONNECT_ARGS)
    yield engine
    await engine.dispose()


class PTBase(DeclarativeBase):
    pass


class Widget(Audited, Versioned, Deactivatable, PTBase):
    __tablename__ = "pt_widgets"
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str | None] = mapped_column(String(100), nullable=True)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"))
    historical: Mapped[bool] = mapped_column(default=False)


class Note(Entity, SoftDeletable, PTBase):
    __tablename__ = "pt_notes"
    __table_args__ = (SoftDeletable.partial_unique("pt_notes_title_live", "title"),)
    title: Mapped[str] = mapped_column(String(50))


class AuditRow(AuditRecordMixin, PTBase):
    __tablename__ = "pt_audit"


class OutboxRow(OutboxRecordMixin, PTBase):
    __tablename__ = "pt_outbox"


class SecurityRow(SecurityLogRecordMixin, PTBase):
    __tablename__ = "pt_security_log"


class TableSettingRow(TableSettingsMixin, PTBase):
    __tablename__ = "pt_table_settings"
    __table_args__ = (sa.UniqueConstraint("resource", name="uq_pt_table_settings_resource"),)


class RunRow(RunRecordMixin, PTBase):
    __tablename__ = "pt_runs"


class SettingRow(Audited, SettingRecordMixin, PTBase):
    __tablename__ = "pt_settings"


class Thing(Entity, PTBase):
    """A stateful aggregate for command / state machine tests."""
    __tablename__ = "pt_things"
    status: Mapped[str] = mapped_column(String(30))
    status_before_hold: Mapped[str | None] = mapped_column(String(30), nullable=True)


class Doc(CreationAudited, PTBase):
    """A document-like row: creation-audited only, with a status machine."""
    __tablename__ = "pt_docs"
    name: Mapped[str] = mapped_column(String(50))
    file_status: Mapped[str] = mapped_column(String(30))


SEQUENCE = sa.Sequence("pt_control_seq", start=100, metadata=PTBase.metadata)


class WidgetRepository(Repository[Widget]):
    model = Widget
    search_fields = ("code", "name")
    sortable = {"code": Widget.code, "name": Widget.name, "price": Widget.price}
    filterable = {
        "active": FilterRule(Widget.active, cast=parse_bool),
        "code": FilterRule(Widget.code, ops=frozenset({"eq", "in", "contains"})),
        "price": FilterRule(Widget.price, ops=frozenset({"range"}), cast=Decimal),
    }
    default_sort = ("code",)
    historical_column = "historical"


class WidgetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    code: str
    name: str
    email: str | None
    price: Decimal
    active: bool
    version: int


class WidgetCreate(BaseModel):
    code: str
    name: str
    email: str | None = None
    price: Decimal = Decimal("0")


class WidgetUpdate(BaseModel):
    code: str | None = None
    name: str | None = None
    email: str | None = None
    price: Decimal | None = None
    active: bool | None = None


class WidgetService(CrudService[Widget, WidgetRead, WidgetCreate, WidgetUpdate]):  # an application service
    repo_cls = WidgetRepository
    read_schema = WidgetRead
    create_schema = WidgetCreate
    update_schema = WidgetUpdate
    read_permission = "pt.read"
    write_permission = "pt.config"
    resource = Resource(path="/widgets")
    csv_columns = ("code", "name", "email", "price", "active")
    csv_key = "code"

    async def validate_create(self, data):
        from uniops_base.errors import BusinessError
        if data.name.lower() == "forbidden":
            raise BusinessError("widget.name_forbidden", "that name is not allowed", {"field": "name"})


@pytest.fixture(scope="session")
def platform_tables(migrated_db):
    eng = sa.create_engine(SYNC_URL)
    PTBase.metadata.drop_all(eng)
    PTBase.metadata.create_all(eng)
    eng.dispose()
    yield
    eng = sa.create_engine(SYNC_URL)
    PTBase.metadata.drop_all(eng)
    eng.dispose()


@pytest_asyncio.fixture
async def clean(platform_tables, db_engine):
    async with db_engine.begin() as conn:
        for t in reversed(PTBase.metadata.sorted_tables):
            await conn.execute(t.delete())
    yield


@pytest.fixture
def session_factory(db_engine, clean):
    return async_sessionmaker(db_engine, **SESSION_OPTIONS)


# The permission checker the services consult: grants per actor (the real one
# is the UniOps role matrix, wired in app/core/deps.py).
GRANTS: dict[uuid.UUID, set[str]] = {}
PT_KEYS = {"pt.read", "pt.config", "pt.operate"}


async def fake_permissions(session, actor, key: str) -> bool:
    return key in GRANTS.get(actor.user_id, set())


def actor_with(*keys: str, name: str = "Someone"):
    from uniops_base.actors import Actor
    a = Actor(uuid.uuid4(), name, role="pt_role")
    GRANTS[a.user_id] = set(keys)
    return a


@pytest.fixture
def uow_factory(session_factory):
    return UnitOfWorkFactory(session_factory, audit=AuditTrail(AuditRow), permissions=fake_permissions)


@pytest.fixture
def person():
    """Holds every pt.* key."""
    return actor_with(*PT_KEYS, name="Pat Person")


@pytest.fixture
def stranger():
    """Authenticated, holds no key."""
    return actor_with(name="Sam Stranger")
