"""PMS Data Import run history names the operator (UI-USER-001, ISS-0420).

The access token carries the user id, not an email, so runs used to store and
show the bare id ("0a42bb17-...")."""
import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.crud import user as user_crud
from app.schemas.auth import RegisterRequest
from app.services import pms_import_runner as runner

URL = "/api/v1/pms-import"


async def _user(test_engine, full_name: str):
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        user = await user_crud.create(db, RegisterRequest(
            email=f"pms-{uuid.uuid4().hex[:8]}@example.com", password="TestPass1!",
            full_name=full_name, role="requester"))
        await db.commit()
    return user


def _run(triggered_by: str, run_id: str = "r1") -> dict:
    return {"id": run_id, "phase": "full", "dry_run": True, "triggered_by": triggered_by,
            "status": "success", "started_at": "2026-12-14T10:00:00+00:00",
            "finished_at": None, "step": "done", "error": None}


@pytest.mark.asyncio
async def test_history_shows_names_for_runs_stored_with_a_user_id(admin_client, test_engine, monkeypatch):
    name = f"Pms Operator {uuid.uuid4().hex[:6]}"
    user = await _user(test_engine, name)
    unknown = str(uuid.uuid4())
    runs = [_run(str(user.id), "a"), _run("Already A Name", "b"), _run(unknown, "c")]
    monkeypatch.setattr(runner, "list_runs", lambda: [dict(r) for r in runs])
    monkeypatch.setattr(runner, "get_run", lambda rid: next((dict(r) for r in runs if r["id"] == rid), None))

    r = await admin_client.get(f"{URL}/runs")
    assert r.status_code == 200, r.text
    assert [x["triggered_by"] for x in r.json()["runs"]] == [name, "Already A Name", unknown]

    one = await admin_client.get(f"{URL}/runs/a")
    assert one.status_code == 200 and one.json()["triggered_by"] == name


@pytest.mark.asyncio
async def test_a_new_run_stores_the_operator_name(admin_client, monkeypatch):
    seen = {}

    def fake_start(phase, dry_run, triggered_by):
        seen["by"] = triggered_by
        return _run(triggered_by)

    monkeypatch.setattr(runner, "start_run", fake_start)
    r = await admin_client.post(f"{URL}/run", json={"phase": "incremental", "dry_run": True})
    assert r.status_code == 202, r.text
    # conftest's admin_client user is "Test system_admin"
    assert seen["by"] == "Test system_admin"
    assert r.json()["triggered_by"] == "Test system_admin"
