"""ISS-0308: New GR failed with a 500 when the GR title was long.

The requester's task title is "<label> — <GR number> — <GR title>", and with a
GR title over ~220 characters it overflowed tasks.title (varchar 255), so the
whole POST /api/v1/gr failed. The task title is now cut to fit (the GR title
part ends with "…"); the GR itself keeps its full title.

Kept apart from test_task_titles_b28.py and free of app.services.task_titles so
it runs (and fails) on the code before the fix too.
"""
import uuid

import pytest

from app.models.task import Task

MAX_LEN = Task.__table__.c.title.type.length
LONG_GR_TITLE = ("Replacement hydraulic pump, seals and fittings for line 3 " * 5)[:255]


async def _create_long_title_gr(admin_client, test_engine, monkeypatch, vendor_code, po_type):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.test_gr import GR_URL, _gr_payload, _make_issued_po

    async def _noop(to, subject, html, **kwargs):
        return None
    monkeypatch.setattr("app.services.email.send_email", _noop)

    assert len(LONG_GR_TITLE) == 255
    po, _ = await _make_issued_po(admin_client, test_engine, vendor_code, po_type=po_type)
    r = await admin_client.post(GR_URL, json=_gr_payload(po["id"], title=LONG_GR_TITLE))
    assert r.status_code == 201, r.text
    gr = r.json()
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        task = (await db.execute(select(Task).where(
            Task.document_id == uuid.UUID(gr["id"]), Task.type == "acknowledge_gr",
            Task.is_completed.is_(False)))).scalar_one()
    return gr, task


@pytest.mark.asyncio
async def test_new_gr_with_a_255_character_title_is_created(admin_client, test_engine, monkeypatch):
    gr, task = await _create_long_title_gr(admin_client, test_engine, monkeypatch, "VND-B28B-LONG", 3)
    assert gr["title"] == LONG_GR_TITLE            # the GR keeps its full title
    assert len(task.title) <= MAX_LEN
    assert task.title.startswith(f"Acknowledge Goods Receipt — {gr['number']} — Replacement hydraulic pump")
    assert task.title.endswith("…")


@pytest.mark.asyncio
async def test_new_service_gr_with_a_255_character_title_is_created(admin_client, test_engine, monkeypatch):
    gr, task = await _create_long_title_gr(admin_client, test_engine, monkeypatch, "VND-B28B-LONGSVC", 4)
    assert gr["gr_type"] == "service"
    assert len(task.title) <= MAX_LEN
    assert task.title.startswith(f"Confirm Service Completion — {gr['number']} — Replacement")
    assert task.title.endswith("…")
