"""UX round 2 (role-management-ux.md §7): an Edit / Delete / Export preview counts inside the holder's View (H2), and a
record says what the person may do to it now (H3: `GET …/{id}/allowed`, from the same engine as the operations)."""
from __future__ import annotations

import pytest_asyncio
from sqlalchemy import select

from uniops_base.identity.models import User
from tests import test_data_rules as dr

http, identity_tables = dr.http, dr.identity_tables
P, T, who, code, role_id = dr.P, dr.T, dr.who, dr.code, dr.role_id
OTTAWA = dr.OTTAWA
THREE = {"field": "name", "op": "in", "value": ["Ottawa", "Toronto rent", "East one"]}
OPEN = {"field": "status", "op": "eq", "value": "open"}


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    a = await dr.started()
    yield a
    dr.use_clock(None)
    await a.engine.dispose()
    dr.df.use_scope_policy(dr.df.Unrestricted())


async def cell(http, app, action: str, mode: str, condition=None, role="writer"):
    r = await http.put(f"{P}/identity/roles/{await role_id(app, role)}/data-rules/{T}/{action}",
                       json={"mode": mode, "condition": condition, "reason": "test"}, headers=who("ava"))
    assert r.status_code == 200, r.text


async def user_id(app, login: str) -> int:
    async with app.session_factory() as s:
        return await s.scalar(select(User.id).where(User.login == login))


async def preview(http, app, action: str, condition, for_user=None):
    r = await http.post(f"{P}/identity/data-rules/preview", headers=who("ava"), json={
        "owner": "role", "owner_id": await role_id(app, "writer"), "record_type": T, "mode": "conditions",
        "condition": condition, "for_user": for_user, "action": action})
    assert r.status_code == 200, r.text
    return r.json()


async def test_an_edit_preview_counts_inside_the_holder_s_view(app, http):
    await cell(http, app, "read", "conditions", THREE)
    wes = await user_id(app, "wes")
    p = await preview(http, app, "write", OTTAWA, wes)
    assert (p["rows"], p["of"], p["within"]) == (1, 3, "theirs")      # admit: 1 of the 3 Wes sees
    assert p["of"] != len(app.ids)                                     # deny: not the viewer's every row
    p = await preview(http, app, "write", {"not": OTTAWA}, wes)
    assert (p["rows"], p["of"]) == (2, 3)                              # a block wider than View counts only View's
    p = await preview(http, app, "write", OPEN)                        # as you: this role's View, among yours
    assert (p["rows"], p["of"], p["within"]) == (3, len(app.ids), "yours")
    p = await preview(http, app, "read", OTTAWA, wes)                  # View itself: as before
    assert p["of"] == len(app.ids) and p["rows"] == 1


async def test_a_record_says_whether_it_may_be_changed_and_why_not(app, http):
    await cell(http, app, "write", "conditions", OPEN)
    done, open_ = app.ids["tor%_x"], app.ids["Ottawa"]
    r = (await http.get(f"{P}/ledgers/{done}/allowed", headers=who("wes"))).json()
    assert r["write"]["allowed"] is False and r["write"]["code"] == "data_rule.write_denied"   # deny
    assert r["write"]["reason"].startswith("You may see this ledger but not change it")
    assert "remove" not in r                                            # a ledger is not deactivatable
    r = (await http.get(f"{P}/ledgers/{open_}/allowed", headers=who("wes"))).json()
    assert r["write"] == {"allowed": True, "code": None, "reason": None}                     # admit
    r = (await http.get(f"{P}/ledgers/{open_}/allowed", headers=who("ray"))).json()          # no write key
    assert r["write"]["allowed"] is False and r["write"]["code"] == "auth.forbidden"
    assert (await http.get(f"{P}/ledgers/99999/allowed", headers=who("wes"))).status_code == 404
