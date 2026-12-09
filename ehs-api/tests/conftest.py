"""Shared fixtures for the ehs-api suite.

Mirrors booking-api's conftest. The test database is `ehs_test` unless
TEST_EHS_DB says otherwise — the knob is that variable, not POSTGRES_DB, which
would also redirect the app's own configuration.

ehs-api does not own `users`, `tasks`, `departments` or `locations`, but its
foreign keys point at them, so `Base.metadata.create_all` materializes the
mirrors here. It also shadows identity's authz tables: uniops_authz reads them
with raw SQL against the same physical database in production, so without them
every permission check would fail for a reason unrelated to what is under test.
"""
import asyncio
import os
import uuid
from collections.abc import AsyncGenerator
from datetime import date, datetime, timedelta, timezone

import pytest
import sqlalchemy
from httpx import ASGITransport, AsyncClient

from app.services import change_log
from jose import jwt
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.db.session as session_module
import app.models  # noqa: F401 — registers every model with Base.metadata
from app.core.config import settings
from app.db.base import Base
from app.db.session import get_session
from app.main import create_app
from app.models.mirrors import User

_base_url, _ = str(settings.DATABASE_URL).rsplit("/", 1)
_TEST_DB_URL = f"{_base_url}/{os.getenv('TEST_EHS_DB', 'ehs_test')}"

_JWT_SECRET = settings.JWT_SECRET_KEY
_JWT_ALG = settings.JWT_ALGORITHM

# Roles that exist before Safety is installed, plus the six it adds.
BASE_ROLES = ("requester", "supervisor", "gm", "opm", "auditor", "system_admin")
EHS_ROLES = ("ehs_manager", "ehs_coordinator", "area_supervisor",
             "jhsc_member", "first_aider", "worker")
ALL_ROLES = BASE_ROLES + EHS_ROLES

# Keys granted to *every active role*, in the order the migrations do it.
# `ehs.action.read` is on this list because 0014 widened it — and it grants it
# while `worker` is still active, deactivating the role in the same migration,
# so worker keeps that one. 0015 and 0016 ran afterwards and passed worker by.
# Getting this wrong is not a test-only problem: the seed is the only place the
# end state of four migrations is written down in one piece.
EVERYONE_KEYS = (
    "ehs.incident.report",   # 0013, worker still active
    "ehs.action.read",       # 0014, worker still active
    "ehs.document.read",     # 0015, worker already retired
    "ehs.permit.request",    # 0016, worker already retired
)
RETIRED_ROLES = ("worker",)  # 0014

# Mirrors identity-api/alembic/versions/0013_ehs_perms.py.
EHS_KEYS = (
    "ehs.incident.report", "ehs.incident.read", "ehs.incident.investigate",
    "ehs.incident.close", "ehs.incident.medical.read",
    "ehs.action.read", "ehs.action.write", "ehs.action.verify",
    "ehs.firstaid.write", "ehs.training.read", "ehs.training.write",
    "ehs.worker.read", "ehs.worker.write",
    "ehs.statutory.manage", "ehs.settings.manage",
    # Added by 0015 / 0016.
    "ehs.document.read", "ehs.document.manage",
    "ehs.jhsc.read", "ehs.jhsc.manage",
    "ehs.asset.read", "ehs.asset.inspect", "ehs.asset.manage",
    # 0028 — putting an item back in service (round 12, FRM-04).
    "ehs.asset.return",
    # 0029 — recording MOL and WSIB filings (UAT 13).
    "ehs.statutory.record",
    # 0030 — scheduling a course session (UAT 22).
    "ehs.training.session",
    "ehs.permit.request", "ehs.permit.read", "ehs.permit.issue",
)
EHS_GRANTS = {
    "ehs.incident.read": ["ehs_manager", "ehs_coordinator", "area_supervisor",
                          "jhsc_member", "auditor"],
    "ehs.incident.investigate": ["ehs_manager", "ehs_coordinator", "area_supervisor"],
    "ehs.incident.close": ["ehs_manager"],
    "ehs.incident.medical.read": ["ehs_manager", "first_aider"],
    "ehs.action.read": ["ehs_manager", "ehs_coordinator", "area_supervisor",
                        "jhsc_member", "worker", "auditor"],
    "ehs.action.write": ["ehs_manager", "ehs_coordinator", "area_supervisor"],
    "ehs.action.verify": ["ehs_manager", "ehs_coordinator"],
    "ehs.firstaid.write": ["ehs_manager", "ehs_coordinator", "first_aider"],
    "ehs.training.read": ["ehs_manager", "ehs_coordinator", "area_supervisor", "auditor"],
    "ehs.training.write": ["ehs_manager", "ehs_coordinator"],
    "ehs.worker.read": ["ehs_manager", "ehs_coordinator", "area_supervisor"],
    "ehs.worker.write": ["ehs_manager", "ehs_coordinator"],
    "ehs.statutory.manage": ["ehs_manager"],
    "ehs.settings.manage": ["ehs_manager"],
    # 0015 — the committee, the document library, the equipment register.
    "ehs.jhsc.read": ["ehs_manager", "ehs_coordinator", "jhsc_member",
                      "area_supervisor", "auditor"],
    "ehs.jhsc.manage": ["ehs_manager", "ehs_coordinator"],
    "ehs.document.manage": ["ehs_manager", "ehs_coordinator"],
    "ehs.asset.read": ["ehs_manager", "ehs_coordinator", "area_supervisor",
                       "jhsc_member", "auditor", "supervisor"],  # supervisor: 0028
    "ehs.asset.inspect": ["ehs_manager", "ehs_coordinator", "area_supervisor", "first_aider"],
    "ehs.asset.manage": ["ehs_manager", "ehs_coordinator"],
    "ehs.asset.return": ["ehs_manager", "ehs_coordinator", "area_supervisor", "supervisor"],
    "ehs.statutory.record": ["ehs_manager", "ehs_coordinator"],
    "ehs.training.session": ["ehs_manager", "ehs_coordinator", "area_supervisor", "supervisor"],
    # 0016 — work permits.
    "ehs.permit.read": ["ehs_manager", "ehs_coordinator", "area_supervisor",
                        "jhsc_member", "first_aider", "auditor"],
    "ehs.permit.issue": ["ehs_manager", "ehs_coordinator", "area_supervisor"],
}

# Ontario statutory holidays for the years the tests reach into.
TEST_HOLIDAYS = [
    (2026, date(2026, 1, 1), "New Year's Day"),
    (2026, date(2026, 2, 16), "Family Day"),
    (2026, date(2026, 4, 3), "Good Friday"),
    (2026, date(2026, 5, 18), "Victoria Day"),
    (2026, date(2026, 7, 1), "Canada Day"),
    (2026, date(2026, 9, 7), "Labour Day"),
    (2026, date(2026, 10, 12), "Thanksgiving"),
    (2026, date(2026, 12, 25), "Christmas Day"),
    (2026, date(2026, 12, 26), "Boxing Day"),
]


def pytest_collection_modifyitems(items):
    """asyncpg connections are loop-bound and session-scoped fixtures hold
    them, so every async test shares the session loop."""
    session_mark = pytest.mark.asyncio(loop_scope="session")
    for item in items:
        if isinstance(item, pytest.Function) and asyncio.iscoroutinefunction(item.function):
            item.add_marker(session_mark, append=False)


@pytest.fixture(scope="session")
async def test_engine():
    engine = create_async_engine(_TEST_DB_URL, echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

        for stmt in (
            "DROP TABLE IF EXISTS role_permission_locks CASCADE",
            "DROP TABLE IF EXISTS role_permissions CASCADE",
            "DROP TABLE IF EXISTS permission_defs CASCADE",
            "DROP TABLE IF EXISTS role_defs CASCADE",
            "DROP TABLE IF EXISTS user_roles CASCADE",
        ):
            await conn.execute(sqlalchemy.text(stmt))
        await conn.execute(sqlalchemy.text(
            "CREATE TABLE role_defs (code varchar(50) PRIMARY KEY, label varchar(100) NOT NULL,"
            " sort integer NOT NULL DEFAULT 0, is_active boolean NOT NULL DEFAULT true,"
            " assignable_as_primary boolean NOT NULL DEFAULT true)"))
        await conn.execute(sqlalchemy.text(
            "CREATE TABLE permission_defs (key varchar(64) PRIMARY KEY, module varchar(20) NOT NULL,"
            " label varchar(120) NOT NULL, sort integer NOT NULL DEFAULT 0)"))
        await conn.execute(sqlalchemy.text(
            "CREATE TABLE role_permissions (role_code varchar(50) NOT NULL,"
            " permission_key varchar(64) NOT NULL, updated_by uuid,"
            " updated_at timestamptz NOT NULL DEFAULT now(),"
            " PRIMARY KEY (role_code, permission_key))"))
        await conn.execute(sqlalchemy.text(
            "CREATE TABLE role_permission_locks (role_code varchar(50) NOT NULL,"
            " permission_key varchar(64) NOT NULL, PRIMARY KEY (role_code, permission_key))"))
        await conn.execute(sqlalchemy.text(
            "CREATE TABLE user_roles (user_id uuid NOT NULL, role_code varchar(50) NOT NULL,"
            " PRIMARY KEY (user_id, role_code))"))

        for i, code in enumerate(ALL_ROLES):
            await conn.execute(sqlalchemy.text(
                "INSERT INTO role_defs (code,label,sort,is_active) VALUES (:c,:c,:s,:a)"),
                {"c": code, "s": i, "a": code not in RETIRED_ROLES})
        for i, key in enumerate(EHS_KEYS):
            await conn.execute(sqlalchemy.text(
                "INSERT INTO permission_defs (key,module,label,sort) VALUES (:k,'ehs',:k,:s)"),
                {"k": key, "s": i})
        # The "every active role" grants. Active *at the time that migration
        # ran* — which is why the first two reach `worker` and the last two
        # do not.
        for key in EVERYONE_KEYS:
            reaches_retired = key in ("ehs.incident.report", "ehs.action.read")
            for code in ALL_ROLES:
                if code in RETIRED_ROLES and not reaches_retired:
                    continue
                await conn.execute(sqlalchemy.text(
                    "INSERT INTO role_permissions (role_code,permission_key)"
                    " VALUES (:r,:k) ON CONFLICT DO NOTHING"), {"r": code, "k": key})
        for key, roles in EHS_GRANTS.items():
            for role in roles:
                await conn.execute(sqlalchemy.text(
                    "INSERT INTO role_permissions (role_code,permission_key) VALUES (:r,:k)"
                    " ON CONFLICT DO NOTHING"), {"r": role, "k": key})

        for year, day, name in TEST_HOLIDAYS:
            await conn.execute(sqlalchemy.text(
                "INSERT INTO ehs_holidays (id,year,holiday_date,name)"
                " VALUES (gen_random_uuid(),:y,:d,:n)"), {"y": year, "d": day, "n": name})

    yield engine
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture(scope="session", autouse=True)
async def _patch_session_factory(test_engine):
    original = session_module.AsyncSessionLocal
    session_module.AsyncSessionLocal = async_sessionmaker(
        test_engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
    yield
    session_module.AsyncSessionLocal = original


@pytest.fixture
async def db_session(test_engine):
    """One savepoint-isolated session per test, always rolled back."""
    conn = await test_engine.connect()
    trans = await conn.begin()
    session = AsyncSession(
        bind=conn, join_transaction_mode="create_savepoint",
        expire_on_commit=False, autoflush=False)
    try:
        yield session
    finally:
        await session.close()
        await trans.rollback()
        await conn.close()


def make_session_override(session: AsyncSession):
    async def _override() -> AsyncGenerator[AsyncSession, None]:
        yield session
    return _override


async def make_user(test_engine, *, role: str = "requester", full_name: str | None = None) -> User:
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    user = User(
        id=uuid.uuid4(),
        full_name=full_name or f"Test {role} {uuid.uuid4().hex[:4]}",
        email=f"{role}-{uuid.uuid4().hex[:8]}@ehs-test.com",
        role=role, is_active=True,
    )
    async with factory() as db:
        db.add(user)
        await db.commit()
    return user


def make_token(user_id: uuid.UUID | str, role: str) -> str:
    return jwt.encode(
        {"sub": str(user_id), "role": role, "type": "access",
         "exp": datetime.now(timezone.utc) + timedelta(hours=8)},
        _JWT_SECRET, algorithm=_JWT_ALG)


def authed_client(token: str, session: AsyncSession | None = None) -> AsyncClient:
    # The change-log listener is registered by the app's lifespan, and
    # ASGITransport does not run one. Registering it here is what the running
    # service does at startup; `install()` is idempotent, so the repetition
    # across fixtures is harmless.
    change_log.install()
    app = create_app()
    if session is not None:
        app.dependency_overrides[get_session] = make_session_override(session)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                       headers={"Authorization": f"Bearer {token}"})


def user_id_of(client: AsyncClient) -> str:
    """Who a test client is signed in as."""
    token = client.headers["Authorization"].split()[1]
    return jwt.get_unverified_claims(token)["sub"]


async def post_hazard(client: AsyncClient, body: dict):
    """★ UAT 20: a new hazard is recorded with at least one root cause and a
    corrective action against it. Tests about something else record one owned
    by whoever records the hazard; a body that names its causes is sent as is."""
    if "causes" not in body:
        body = {**body, "causes": [{
            "cause_type": "root", "label": "Not yet known",
            "action": {"title": "Find out why it is there", "owner_id": user_id_of(client),
                       "due_date": (date.today() + timedelta(days=30)).isoformat()}}]}
    return await client.post("/api/v1/hazards", json=body)


async def hazard_on_file(db: AsyncSession, client: AsyncClient, body: dict) -> dict:
    """A hazard as recorded before UAT 20 — nothing on it, no cause, no
    action — for tests about what is done to one afterwards. Written directly:
    the API no longer records a hazard without them."""
    from app.crud import hazard as hazard_crud
    made = await hazard_crud.create_hazard(db, dict(body), creator_id=uuid.UUID(user_id_of(client)))
    await db.flush()
    return {"id": str(made.id), "hazard_no": made.hazard_no, "title": made.title}


@pytest.fixture
async def worker(test_engine, db_session):
    user = await make_user(test_engine, role="requester")
    async with authed_client(make_token(user.id, user.role), db_session) as c:
        yield user, c


@pytest.fixture
async def hse_manager(test_engine, db_session):
    user = await make_user(test_engine, role="ehs_manager")
    async with authed_client(make_token(user.id, user.role), db_session) as c:
        yield user, c


@pytest.fixture
async def auditor(test_engine, db_session):
    user = await make_user(test_engine, role="auditor")
    async with authed_client(make_token(user.id, user.role), db_session) as c:
        yield user, c
