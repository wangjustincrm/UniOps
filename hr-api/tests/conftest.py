"""hr-api test fixtures.

The hr_* schema comes from the real alembic migrations. The tables other services
own (Staff, Org Chart, users, identity's role tables, the Task Inbox) are created
here with only the columns hr-api reads, so the tests do not depend on those
services' migrations.
"""
import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient
from jose import jwt
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

os.environ.setdefault("JWT_SECRET_KEY", "test-secret")
os.environ["HR_SWEEP_ENABLED"] = "false"

from app.core.config import settings  # noqa: E402
from app.db.session import get_session  # noqa: E402
from app.main import app  # noqa: E402

TEST_DB = os.getenv("TEST_HR_DB", "hr_test")
TEST_HOST = os.getenv("TEST_PG_HOST", "localhost")
TEST_USER = os.getenv("TEST_PG_USER", "epms")
TEST_PASSWORD = os.getenv("TEST_PG_PASSWORD", "epms_dev")
TEST_PORT = os.getenv("TEST_PG_PORT", "5432")
ASYNC_URL = f"postgresql+asyncpg://{TEST_USER}:{TEST_PASSWORD}@{TEST_HOST}:{TEST_PORT}/{TEST_DB}"
SYNC_URL = f"postgresql+psycopg2://{TEST_USER}:{TEST_PASSWORD}@{TEST_HOST}:{TEST_PORT}/{TEST_DB}"

EXTERNAL = """
create table departments (id uuid primary key, code varchar(20), name varchar(255) not null);
create table employees (id uuid primary key, employee_number varchar(6) not null unique,
  display_name varchar(255) not null, job_title varchar(255), department_id uuid, source varchar(10) not null default 'adp',
  status varchar(10) not null default 'active', hire_date date, pay_type varchar(10),
  is_manager boolean not null default false);
create table org_nodes (id uuid primary key, employee_id uuid unique, name varchar(255), title varchar(255),
  parent_id uuid);
create table org_units (id uuid primary key, department_id uuid unique, head_employee_id uuid);
create table users (id uuid primary key, email varchar(255) not null, full_name varchar(255) not null,
  is_active boolean not null default true, erp_person_code varchar(50), role varchar(50));
create table tasks (id uuid primary key, type varchar(40) not null, priority varchar(10) not null default 'normal',
  document_type varchar(10) not null, document_id uuid not null, document_number varchar(40) not null,
  assigned_role varchar(50) not null, assigned_user_id uuid, title varchar(255) not null, description text,
  due_date date, notify_vars jsonb, notified_at timestamptz, is_completed boolean not null default false, completed_at timestamptz,
  created_at timestamptz not null default now(), updated_at timestamptz not null default now());
create table role_defs (code varchar(50) primary key, is_active boolean not null default true);
create table permission_defs (key varchar(100) primary key);
create table user_roles (user_id uuid not null, role_code varchar(50) not null);
create table role_permissions (role_code varchar(50) not null, permission_key varchar(100) not null);
create table role_permission_locks (role_code varchar(50) not null, permission_key varchar(100) not null);
insert into role_defs(code) values ('system_admin'), ('requester'), ('hr_performance'), ('hr');
insert into permission_defs(key) values ('hr.performance.admin'), ('employee.view');
insert into role_permissions values ('hr_performance', 'hr.performance.admin'),
  ('system_admin', 'employee.view'), ('hr', 'employee.view');
"""


def _migrate():
    if not TEST_DB.endswith("_test"):
        raise RuntimeError(f"refusing to reset {TEST_DB!r}: TEST_HR_DB must end in _test")
    eng = sa.create_engine(SYNC_URL, isolation_level="AUTOCOMMIT")
    with eng.connect() as conn:
        conn.execute(sa.text("DROP SCHEMA public CASCADE"))
        conn.execute(sa.text("CREATE SCHEMA public"))
    eng.dispose()
    env = dict(os.environ, POSTGRES_HOST=TEST_HOST, POSTGRES_PORT=TEST_PORT, POSTGRES_USER=TEST_USER,
               POSTGRES_PASSWORD=TEST_PASSWORD, POSTGRES_DB=TEST_DB)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    done = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=root, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if done.returncode:
        raise RuntimeError(done.stdout.decode())
    eng = sa.create_engine(SYNC_URL)
    with eng.begin() as conn:
        for stmt in EXTERNAL.strip().split(";"):
            if stmt.strip():
                conn.execute(sa.text(stmt))
    eng.dispose()


@pytest_asyncio.fixture
async def db():
    _migrate()
    engine = create_async_engine(ASYNC_URL, connect_args={"ssl": False})
    Session = async_sessionmaker(engine, expire_on_commit=False)
    async with Session() as session:
        yield session
    await engine.dispose()


def token(user_id, role="requester") -> str:
    return jwt.encode({"sub": str(user_id), "role": role, "type": "access",
                       "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
                      settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


@pytest_asyncio.fixture
async def as_user(db):
    """as_user(user) -> an AsyncClient signed in as that user, sharing the test session."""
    async def _session():
        yield db
    app.dependency_overrides[get_session] = _session
    clients = []

    async def make(user: dict) -> AsyncClient:
        c = AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                        headers={"Authorization": f"Bearer {token(user['id'], user.get('role', 'requester'))}"})
        clients.append(c)
        return c
    yield make
    for c in clients:
        await c.aclose()
    app.dependency_overrides.clear()


class World:
    """A small company: a department, people on the Org Chart, their sign-ins."""

    def __init__(self, db):
        self.db = db
        self.dept = uuid.uuid4()

    async def run(self, sql, **params):
        await self.db.execute(sa.text(sql), params)

    async def setup(self):
        await self.run("insert into departments(id, code, name) values (:id, '0105', 'Quality Assurance')", id=self.dept)
        return self

    async def employee(self, number, name, title, *, parent=None, status="active", user=True, role="requester",
                       hire_date=None):
        eid, nid = uuid.uuid4(), uuid.uuid4()
        await self.run("insert into employees(id, employee_number, display_name, job_title, department_id, status, hire_date)"
                       " values (:id, :n, :name, :t, :d, :s, :h)", id=eid, n=number, name=name, t=title,
                       d=self.dept, s=status, h=hire_date)
        await self.run("insert into org_nodes(id, employee_id, parent_id) values (:id, :e, :p)",
                       id=nid, e=eid, p=parent["node"] if parent else None)
        person = {"id": None, "employee_id": eid, "node": nid, "number": number, "name": name, "role": role}
        if user:
            uid = uuid.uuid4()
            await self.run("insert into users(id, email, full_name, erp_person_code, role) values (:id, :e, :n, :c, :r)",
                           id=uid, e=f"{number}@example.com", n=name, c=number, r=role)
            person["id"] = uid
        return person

    async def grant(self, person, role):
        await self.run("insert into user_roles(user_id, role_code) values (:u, :r)", u=person["id"], r=role)

    async def head(self, person):
        await self.run("insert into org_units(id, department_id, head_employee_id) values (:id, :d, :h)",
                       id=uuid.uuid4(), d=self.dept, h=person["employee_id"])


@pytest_asyncio.fixture
async def world(db):
    return await World(db).setup()
