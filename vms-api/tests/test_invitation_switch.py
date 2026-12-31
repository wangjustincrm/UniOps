"""The invitations release switch: off / pilot / on (VMS Admin → Invitations).

The rest of the suite runs in mode "on" (tests/conftest.py seeds it). Every
test here sets the mode it needs; the autouse fixture puts "on" back.
Every denial test has a matching admission test next to it.
"""
import uuid

import pytest
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.crud import badge as badge_crud
from app.models.vms_config import VmsConfig
from tests.conftest import authed_client, make_token, make_user
from tests.test_invitation_checkin import _confirmed, _print, _token_of, _verify_id
from tests.test_invitations import (  # noqa: F401  (fixtures used by name)
    GMP_ANSWERS,
    Browser,
    _audit_rows,
    _create,
    _factory,
    _fresh_limiter,
    _payload,
    public_client,
    sent_emails,
)

NOT_FOUND = {"detail": "Not Found"}


async def _set_mode(test_engine, mode: str, pilot=()) -> None:
    async with _factory(test_engine)() as db:
        await db.execute(update(VmsConfig).values(
            invitations_mode=mode, invitations_pilot_user_ids=[str(u) for u in pilot],
        ))
        await db.commit()


@pytest.fixture(autouse=True)
async def switch(test_engine):
    """`await switch("pilot", [user.id])`; back to "on" afterwards."""
    async def _set(mode: str, pilot=()) -> None:
        await _set_mode(test_engine, mode, pilot)

    yield _set
    await _set_mode(test_engine, "on")


async def _host_calls(client, inv_id: str) -> list:
    """Every kind of Host invitation route, with plausible bodies."""
    fake = uuid.uuid4()
    return [
        await client.post("/api/v1/invitations", json={}),
        await client.get("/api/v1/invitations"),
        await client.get(f"/api/v1/invitations/{inv_id}"),
        await client.patch(f"/api/v1/invitations/{inv_id}", json={"message": "x"}),
        await client.post(f"/api/v1/invitations/{inv_id}/cancel"),
        await client.post(f"/api/v1/invitations/{inv_id}/regenerate-link"),
        await client.post(f"/api/v1/invitations/{inv_id}/resend"),
        await client.post(f"/api/v1/invitations/{inv_id}/confirm"),
        await client.post(f"/api/v1/invitations/{inv_id}/entries/{fake}/confirm"),
        await client.post(f"/api/v1/invitations/{inv_id}/entries/{fake}/remove", json={}),
        await client.post(f"/api/v1/invitations/{inv_id}/send-back", json={"note": "Please fix"}),
        await client.post(f"/api/v1/invitations/{inv_id}/check-out-day",
                          json={"visit_date": "2026-01-01"}),
    ]


# ── off ─────────────────────────────────────────────────────────────────────-

async def test_off_host_api_is_404_for_host_and_admin(requester, admin, switch, sent_emails):
    _, client = requester
    _, ac = admin
    body, _ = await _create(client)
    await switch("off")
    nowhere = await client.get("/api/v1/no-such-route")
    assert nowhere.status_code == 404
    for c in (client, ac):
        for resp in await _host_calls(c, body["id"]):
            assert resp.status_code == 404, (resp.request.url, resp.text)
            assert resp.json() == nowhere.json() == NOT_FOUND
    # Still needs a login first (not a 404 to anonymous callers).
    async with public_client() as pc:
        assert (await pc.get("/api/v1/invitations")).status_code in (401, 403)

    # Admission: on again, the same Host and admin reach the routes.
    await switch("on")
    for c in (client, ac):
        assert (await c.get("/api/v1/invitations")).status_code == 200
        assert (await c.get(f"/api/v1/invitations/{body['id']}")).status_code == 200
        assert (await c.post("/api/v1/invitations/" + body["id"] + "/check-out-day",
                             json={"visit_date": "2026-01-01"})).status_code != 404
    assert (await client.post("/api/v1/invitations", json={})).status_code == 422


async def test_off_public_form_is_the_unknown_link_404(requester, switch, sent_emails):
    _, client = requester
    _, token = await _create(client)
    await switch("off")
    async with public_client() as pc:
        b = Browser(pc, token)
        unknown = await pc.get("/api/v1/public/invitations/no-such-token")
        got = await b.form()
        added = await b.add()
        changed = await b.put(str(uuid.uuid4()))
        removed = await b.delete(str(uuid.uuid4()))
    assert unknown.status_code == 404
    for resp in (got, added, changed, removed):
        assert resp.status_code == 404 and resp.json() == unknown.json()

    # Admission: pilot (no one on the list) and on: the link works.
    for mode in ("pilot", "on"):
        await switch(mode)
        async with public_client() as pc:
            b = Browser(pc, token)
            assert (await b.form()).status_code == 200
            assert (await b.add(first_name=f"Ok{mode}")).status_code == 201


async def test_off_rate_limit_still_runs_first(requester, monkeypatch, switch, sent_emails):
    _, client = requester
    _, token = await _create(client)
    await switch("off")
    monkeypatch.setattr(settings, "PUBLIC_RATE_LOAD_LIMIT", 2)
    async with public_client("203.0.113.90") as pc:
        for _ in range(2):
            assert (await pc.get(f"/api/v1/public/invitations/{token}")).status_code == 404
        assert (await pc.get(f"/api/v1/public/invitations/{token}")).status_code == 429
        assert (await pc.get("/api/v1/public/my-visit/anything")).status_code == 429
    # Admission: another address, mode on, gets the form.
    await switch("on")
    async with public_client("203.0.113.91") as pc:
        assert (await pc.get(f"/api/v1/public/invitations/{token}")).status_code == 200


async def test_off_my_visit_and_check_in_are_the_unknown_token_404(requester, admin, switch, sent_emails):
    _, client = requester
    _, ac = admin
    _, rows = await _confirmed(client, [{"first_name": "Shut"}])
    token = _token_of(rows["Shut"])
    await switch("off")
    async with public_client() as pc:
        unknown_mine = await pc.get("/api/v1/public/my-visit/no-such-token")
        mine = await pc.get(f"/api/v1/public/my-visit/{token}")
    assert mine.status_code == 404 and mine.json() == unknown_mine.json()
    for c in (client, ac):
        unknown = await c.get("/api/v1/check-in/no-such-token")
        got = await c.get(f"/api/v1/check-in/{token}")
        conf = await c.post(f"/api/v1/check-in/{token}/confirm-declaration")
        assert got.status_code == conf.status_code == unknown.status_code == 404
        assert got.json() == conf.json() == unknown.json()

    # Admission: pilot with nobody on the list — the visitor's page works and
    # whoever is at reception (here an admin, not on the list) checks in.
    await switch("pilot")
    async with public_client() as pc:
        assert (await pc.get(f"/api/v1/public/my-visit/{token}")).status_code == 200
    assert (await ac.get(f"/api/v1/check-in/{token}")).status_code == 200
    assert (await client.get(f"/api/v1/check-in/{token}")).status_code == 200


async def test_features_endpoint(requester, admin, switch, test_engine):
    user, client = requester
    admin_user, ac = admin
    await switch("off")
    for c in (client, ac):
        resp = await c.get("/api/v1/features")
        assert resp.status_code == 200
        assert resp.json() == {"invitations": False, "invitation_check_in": False}
    await switch("pilot", [user.id])
    assert (await client.get("/api/v1/features")).json() == {"invitations": True, "invitation_check_in": True}
    assert (await ac.get("/api/v1/features")).json() == {"invitations": False, "invitation_check_in": True}
    await switch("on")
    for c in (client, ac):
        assert (await c.get("/api/v1/features")).json() == {"invitations": True, "invitation_check_in": True}
    # Needs a login.
    async with public_client() as pc:
        assert (await pc.get("/api/v1/features")).status_code in (401, 403)


# ── pilot ───────────────────────────────────────────────────────────────────-

async def test_pilot_admits_only_listed_users(requester, admin, test_engine, switch, sent_emails):
    pilot_user, pilot = requester
    admin_user, ac = admin
    other = await make_user(test_engine, role="requester")
    await switch("pilot", [pilot_user.id])

    # Admission: the listed Host creates, lists and opens an invitation.
    body, token = await _create(pilot)
    assert (await pilot.get("/api/v1/invitations")).status_code == 200
    assert (await pilot.get(f"/api/v1/invitations/{body['id']}")).status_code == 200
    # Its link works for the visitor.
    async with public_client() as pc:
        assert (await Browser(pc, token).add()).status_code == 201

    # Denial: an unlisted user and an unlisted admin get 404 everywhere.
    async with authed_client(make_token(other.id, other.role)) as oc:
        for c in (oc, ac):
            for resp in await _host_calls(c, body["id"]):
                assert resp.status_code == 404 and resp.json() == NOT_FOUND

    # Admission: the admin adds themselves to the list.
    await switch("pilot", [pilot_user.id, admin_user.id])
    assert (await ac.get("/api/v1/invitations")).status_code == 200
    assert (await ac.get(f"/api/v1/invitations/{body['id']}")).status_code == 200


# ── on ──────────────────────────────────────────────────────────────────────-

async def test_on_admits_everyone(requester, admin, auditor, test_engine, switch, sent_emails):
    _, client = requester
    _, ac = admin
    _, auc = auditor
    other = await make_user(test_engine, role="requester")
    await switch("on")
    async with authed_client(make_token(other.id, other.role)) as oc:
        for c in (client, ac, auc, oc):
            assert (await c.get("/api/v1/invitations")).status_code == 200
        assert (await oc.post("/api/v1/invitations", json={})).status_code == 422  # reached the route
    body, _ = await _create(client)
    async with authed_client(make_token(other.id, other.role)) as oc:
        assert (await oc.post("/api/v1/invitations", json=_payload())).status_code == 201
    # Denial (the switch is not the only rule): an auditor still cannot create.
    assert (await auc.post("/api/v1/invitations", json=_payload())).status_code == 403
    assert (await ac.get(f"/api/v1/invitations/{body['id']}")).status_code == 200


# ── Switching off keeps the visits ──────────────────────────────────────────-

async def test_switching_off_keeps_invitation_visits_usable(requester, switch, sent_emails):
    _, client = requester
    _, rows = await _confirmed(client, [{"first_name": "Keep"}])
    _, gmp = await _confirmed(client, [{"first_name": "Gmp", "health_answers": GMP_ANSWERS}],
                              access_area="production_gmp")
    visit_id, gmp_id = rows["Keep"]["visit_id"], gmp["Gmp"]["visit_id"]
    await switch("off")

    # Visit detail, list, badge (check-in) and check-out all keep working.
    detail = await client.get(f"/api/v1/visits/{visit_id}")
    assert detail.status_code == 200 and detail.json()["invitation_id"]
    assert (await client.get("/api/v1/visits")).status_code == 200
    await _verify_id(client, visit_id)
    resp = await _print(client, visit_id)
    assert resp.status_code == 201 and resp.json()["status"] == "checked_in"
    resp = await client.post(f"/api/v1/visits/{visit_id}/check-out", json={"badge_returned": True})
    assert resp.status_code == 200 and resp.json()["status"] == "checked_out"

    # The badge gate's "confirmed today" rule still applies to the GMP visit.
    await _verify_id(client, gmp_id)
    resp = await _print(client, gmp_id)
    assert resp.status_code == 422 and resp.json()["detail"] == badge_crud.NOT_CONFIRMED_TODAY
    # Admission: the visitor answers again on the visit page; then it prints.
    answers = [{"id": k, "answer": v} for k, v in GMP_ANSWERS.items()]
    resp = await client.post(f"/api/v1/visits/{gmp_id}/health-declaration",
                             json={"answers": answers, "safety_training_confirmed": True})
    assert resp.status_code == 201, resp.text
    assert (await _print(client, gmp_id)).status_code == 201


# ── The admin setting ───────────────────────────────────────────────────────-

async def test_admin_setting_refused_for_non_admin(requester, auditor):
    for _, c in (requester, auditor):
        assert (await c.get("/api/v1/admin/invitations-switch")).status_code == 403
        assert (await c.put("/api/v1/admin/invitations-switch",
                            json={"mode": "on", "pilot_user_ids": []})).status_code == 403


async def test_admin_setting_saves_and_is_audited(admin, requester, test_engine, switch):
    admin_user, ac = admin
    pilot_user, pilot = requester
    await switch("off")
    resp = await ac.get("/api/v1/admin/invitations-switch")
    assert resp.status_code == 200 and resp.json() == {"mode": "off", "pilot_users": []}

    resp = await ac.put("/api/v1/admin/invitations-switch",
                        json={"mode": "pilot", "pilot_user_ids": [str(pilot_user.id), str(pilot_user.id)]})
    assert resp.status_code == 200, resp.text
    got = resp.json()
    assert got["mode"] == "pilot"
    assert got["pilot_users"] == [{"id": str(pilot_user.id), "name": pilot_user.full_name,
                                   "email": pilot_user.email, "is_active": True}]
    assert (await ac.get("/api/v1/admin/invitations-switch")).json() == got
    # It takes effect at once.
    assert (await pilot.get("/api/v1/features")).json()["invitations"] is True

    rows = await _audit_rows(test_engine, action_type="admin.invitations_switch.update",
                             user_id=admin_user.id)
    assert len(rows) == 1
    assert rows[0].old_value == {"mode": "off", "pilot_user_ids": []}
    assert rows[0].new_value == {"mode": "pilot", "pilot_user_ids": [str(pilot_user.id)]}

    # Refusals: an unknown user id, an unknown mode. Nothing changes.
    assert (await ac.put("/api/v1/admin/invitations-switch",
                         json={"mode": "on", "pilot_user_ids": [str(uuid.uuid4())]})).status_code == 422
    assert (await ac.put("/api/v1/admin/invitations-switch",
                         json={"mode": "maybe", "pilot_user_ids": []})).status_code == 422
    assert (await ac.get("/api/v1/admin/invitations-switch")).json()["mode"] == "pilot"
    assert len(await _audit_rows(test_engine, action_type="admin.invitations_switch.update",
                                 user_id=admin_user.id)) == 1


async def test_mode_column_default_and_check(test_engine):
    col = VmsConfig.__table__.c.invitations_mode
    assert col.server_default.arg.text == "'off'"
    async with _factory(test_engine)() as db:
        with pytest.raises(IntegrityError):
            await db.execute(update(VmsConfig).values(invitations_mode="maybe"))
        await db.rollback()
    # Admission: a valid value is accepted.
    async with _factory(test_engine)() as db:
        await db.execute(update(VmsConfig).values(invitations_mode="pilot"))
        await db.commit()
