"""The demo against a disposable database (scripts/test.sh): schema dropped, tables created, synthetic data seeded."""
from __future__ import annotations

import os

import pytest
import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient

from uniops_base import data_filter

from demo_app.main import build
from demo_app.seed import seed

# A restricted record table read through Core (no criterion reaches it): refused in the tests (data_filter.CORE_BYPASS).
data_filter.CORE_BYPASS.mode = data_filter.REFUSE

URL = os.environ.get("DEMO_DATABASE_URL", "")
if not URL.rsplit("/", 1)[-1].endswith("_test"):
    raise RuntimeError("DEMO_DATABASE_URL must name a disposable *_test database (run scripts/test.sh)")


@pytest.fixture(autouse=True)
def _fresh_schema():
    eng = sa.create_engine(URL.replace("+asyncpg", "+psycopg2"), isolation_level="AUTOCOMMIT")
    with eng.connect() as conn:
        conn.execute(sa.text("DROP SCHEMA public CASCADE"))
        conn.execute(sa.text("CREATE SCHEMA public"))
    eng.dispose()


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


@pytest_asyncio.fixture
async def demo():
    assert await seed(URL) == 120
    app = build(URL)
    yield app
    await app.engine.dispose()


@pytest_asyncio.fixture
async def http(demo):
    fastapi_app = demo.create()
    async with fastapi_app.router.lifespan_context(fastapi_app):  # the start-up checks run, as in a real start
        async with AsyncClient(transport=ASGITransport(app=fastapi_app, raise_app_exceptions=False),
                               base_url="http://t/api/v1") as c:
            yield c
