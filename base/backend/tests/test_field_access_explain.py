"""Field access, P1.4 slice 3 in the base (docs/design/p1-4-field-access.md §13): the explainer's field answer ("why
can't Ray see Amount"), its sources in words that agree with the level, and the condition builder leaving out a field
hidden for you (§4.9). Over the data rules test app (tests/test_data_rules.py), where Ledger declares Amount. Each rule
has a deny and an admit."""
from __future__ import annotations

import pytest_asyncio
from sqlalchemy import select

from tests import test_data_rules as dr
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from uniops_base import data_filter as df
from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity.models import FieldAccessLevel, Role, User

P, T = dr.P, dr.T


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    a = await dr.started()
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        for key in ("reader", "delegate"):  # Amount hidden for Ray and for Del
            rid = await s.scalar(select(Role.id).where(Role.key == key))
            s.add(FieldAccessLevel(role_ref=rid, record_type=T, field="amount", level="hidden"))
        await uow.commit()
    yield a
    dr.use_clock(None)
    await a.engine.dispose()
    df.use_scope_policy(df.Unrestricted())


@pytest_asyncio.fixture
async def http(app):
    async with dr.AsyncClient(transport=dr.ASGITransport(app=app.create(), raise_app_exceptions=False),
                              base_url="http://t") as c:
        yield c


async def user_id(app, login: str) -> int:
    async with app.session_factory() as s:
        return await s.scalar(select(User.id).where(User.login == login))


async def explain(http, app, login: str, field: str):
    return await http.post(f"{P}/identity/data-rules/explain", headers=dr.who("ava"), json={
        "user_id": await user_id(app, login), "record_type": T, "record_id": app.ids["Ottawa"], "field": field})


async def field_of(http, app, login: str) -> dict:
    r = await explain(http, app, login, "amount")
    assert r.status_code == 200, r.text
    return r.json()["field"]


async def test_the_explainer_says_why_a_person_sees_a_field_as_they_do(app, http):
    f = await field_of(http, app, "ray")
    assert f["level"] == "hidden" and f["summary"] == "Ray Reader does not see Amount."             # deny
    assert [(s["name"], s["key"], s["level"], s["words"], s["counts_here"]) for s in f["sources"]] == [
        ("Reader", "read", "hidden", "Hidden", True)]
    f = await field_of(http, app, "wes")
    assert f["level"] == "editable" and f["summary"] == "Wes Writer sees and may change Amount."   # admit
    r = await explain(http, app, "ray", "name")
    assert r.status_code == 422 and dr.code(r) == "field_access.invalid"  # not an access field


async def test_a_view_key_alone_says_read_only_in_the_same_words_as_the_level(app, http):
    f = await field_of(http, app, "dan")                                                 # deny: the View key alone
    assert f["level"] == "read_only"
    assert [(s["name"], s["key"], s["level"], s["words"]) for s in f["sources"]] == [
        ("given directly", "read", "editable", "Visible; no Edit key, so read-only")]
    f = await field_of(http, app, "wes")                                                 # admit: the Edit key too
    assert {(s["key"], s["words"]) for s in f["sources"]} == {("read", "Visible"), ("write", "Editable")}
    r = await http.get(f"{P}/identity/users/{await user_id(app, 'dan')}/access", headers=dr.who("ava"))
    assert r.status_code == 200, r.text
    ent = next(e for m in r.json()["modules"] for e in m["entities"] if e["record_type"] == T)
    amount = next(x for x in ent["fields"] if x["name"] == "amount")
    assert [s["words"] for s in amount["sources"]] == ["Visible; no Edit key, so read-only"]   # the person view


async def test_the_condition_builder_leaves_out_a_field_hidden_for_you(app, http):
    def names(r) -> list[str]:
        assert r.status_code == 200, r.text
        return [f["name"] for f in next(t for t in r.json() if t["key"] == T)["fields"]]
    types = f"{P}/identity/data-rules/types"
    assert "amount" not in names(await http.get(types, headers=dr.who("del")))          # deny: Del sees it hidden
    assert "amount" in names(await http.get(types, headers=dr.who("ava")))              # admit
    cell = f"{P}/identity/roles/{await dr.role_id(app, 'reader')}/data-rules/{T}/read"
    condition = {"field": "amount", "op": "eq", "value": 1}
    r = await http.put(cell, headers=dr.who("del"), json={"mode": "conditions", "reason": "t", "condition": condition})
    assert r.status_code == 422 and "Amount: a field you cannot see" in r.text, r.text  # refused
