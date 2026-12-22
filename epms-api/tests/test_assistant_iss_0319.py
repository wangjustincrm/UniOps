"""ISS-0319: every statement of an Assistant query runs read-only and time-limited.

The totals of a grouped query (and the scope lookups) ran before
"SET LOCAL TRANSACTION READ ONLY" and "SET LOCAL statement_timeout" were set, so
they had neither (AST-002). The two are now the first statements the engine sends.
"""
import uuid

from jose import jwt
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings


def _uid(client) -> uuid.UUID:
    token = client.headers["Authorization"].split()[1]
    return uuid.UUID(jwt.decode(token, settings.JWT_SECRET_KEY,
                                algorithms=[settings.JWT_ALGORITHM])["sub"])


async def test_limits_come_before_every_read_the_totals_included(test_engine, admin_client):
    from app.core.access_scope import build_scope
    from app.services import controlled_query as cq

    sent: list[str] = []

    def keep(conn, cursor, statement, params, context, executemany):
        sent.append(" ".join(statement.split()))

    async with async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)() as db:
        scope = await build_scope(db, {"sub": str(_uid(admin_client)), "role": "system_admin"})
        await db.commit()               # the scope's own reads are not the query's
        event.listen(test_engine.sync_engine, "before_cursor_execute", keep)
        try:
            out = await cq.execute(db, {"entity": "purchase_order", "metrics": ["count", "amount"],
                                        "group_by": ["vendor_name"]}, scope)
        finally:
            event.remove(test_engine.sync_engine, "before_cursor_execute", keep)
            await db.rollback()

    assert "totals" in out                       # a grouped query with its totals
    reads = [i for i, s in enumerate(sent) if s.upper().startswith(("SELECT", "WITH"))]
    read_only = next(i for i, s in enumerate(sent) if "TRANSACTION READ ONLY" in s.upper())
    timeout = next(i for i, s in enumerate(sent) if "STATEMENT_TIMEOUT" in s.upper())
    assert reads, sent
    assert read_only < reads[0] and timeout < reads[0], sent
