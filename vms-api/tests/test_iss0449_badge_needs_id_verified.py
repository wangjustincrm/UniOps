"""A badge prints, and the visitor is checked in, only when every visitor of the
visit is ID verified — whichever page asks (VMS-CI-005, OI-15, ISS-0449).

The visit page already refused; /badge/<visit id> opened by its URL printed
and checked the visitor in anyway, because the server never checked.
"""
import uuid

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.visit import Visit
from app.models.visitor import Visitor


async def _visitor(client, *, verified: bool) -> str:
    r = await client.post("/api/v1/visitors", json={
        "first_name": "Badge", "last_name": f"Gate{uuid.uuid4().hex[:4]}",
        "company_name": "TestCo", "phone": "+1-555-0100", "email": None,
        "visitor_type": "supplier", "id_verified": verified,
    })
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _visit(client, host_id: str, visitor_id: str) -> dict:
    from tests.test_badge import _visit_payload
    r = await client.post("/api/v1/visits", json=_visit_payload(visitor_id, host_id))
    assert r.status_code == 201, r.text
    return r.json()


async def _print(client, visit_id):
    return await client.post(f"/api/v1/visits/{visit_id}/print-badge",
                             json={"template_used": "standard"})


@pytest.mark.asyncio
async def test_unverified_visitor_gets_no_badge_and_is_not_checked_in(test_engine, requester):
    user, client = requester
    visit = await _visit(client, str(user.id), await _visitor(client, verified=False))

    r = await _print(client, visit["id"])

    assert r.status_code == 422
    assert "ID Verified" in r.json()["detail"]
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        row = (await db.execute(select(Visit).where(Visit.id == uuid.UUID(visit["id"])))).scalar_one()
    assert row.status.value == "confirmed"
    assert row.actual_arrival is None


@pytest.mark.asyncio
async def test_verified_visitor_prints_and_checks_in(requester):
    user, client = requester
    visit = await _visit(client, str(user.id), await _visitor(client, verified=True))

    r = await _print(client, visit["id"])

    assert r.status_code == 201, r.text
    assert r.json()["status"] == "checked_in"


@pytest.mark.asyncio
async def test_one_unverified_companion_blocks_the_badge(test_engine, requester):
    user, client = requester
    visit = await _visit(client, str(user.id), await _visitor(client, verified=True))
    companion = await _visitor(client, verified=False)
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        await db.execute(update(Visit).where(Visit.id == uuid.UUID(visit["id"]))
                         .values(additional_visitor_ids=[companion]))
        await db.commit()

    assert (await _print(client, visit["id"])).status_code == 422

    async with factory() as db:
        await db.execute(update(Visitor).where(Visitor.id == uuid.UUID(companion))
                         .values(id_verified=True))
        await db.commit()
    assert (await _print(client, visit["id"])).status_code == 201
