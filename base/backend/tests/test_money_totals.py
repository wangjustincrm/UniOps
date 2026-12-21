"""Totals over a hidden money field (P1.4 §4.3; p1-4 limit 5): an amount summed per its currency, where the amount or
the currency may be hidden from the person. A hidden amount is neither summed nor named, in the list's totals, its
groups' totals and the roll-up; a hidden currency is never told by the totals either (they are not split by it), nor by a
filter, a sort (the list's own included), a group, the roll-up's split, /meta or an exported file. Each refusal has its
admission beside it."""
from __future__ import annotations

from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import Header
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Integer, Numeric, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base import data_filter as df
from uniops_base import identity
from uniops_base.actors import SYSTEM_ACTOR, Actor
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.entities import Audited
from uniops_base.field_access import AccessField, FieldAccess
from uniops_base.identity.models import FieldAccessLevel, IdentityBase
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.records import Record
from uniops_base.registry import Registry
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.rollup import RollupService, rollup_router
from uniops_base.sensitive import MaskedRead
from uniops_base.services import ReadOnlyService
from uniops_base.tree import Hierarchical
from tests.conftest import ASYNC_URL, AuditRow
from tests.test_field_access import NETWORK, who
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

P = "/api/v1"
T = "mt.bill"


class MBase(DeclarativeBase):
    pass


class M(Record):
    __record_registry__ = Registry("money totals test types")


class Desk(M, Hierarchical, MBase, record_type="mt.desk", label="Desk", read="mt.read"):
    __tablename__ = "mt_desks"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50))


class Bill(M, FieldAccess, Audited, MBase, record_type=T, label="Bill", read="mt.read",
           access_fields={"amount": AccessField("Amount"), "currency": AccessField("Currency")}):
    __tablename__ = "mt_bills"
    name: Mapped[str] = mapped_column(String(50), unique=True)
    vendor: Mapped[str] = mapped_column(String(50))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3))
    desk_id: Mapped[int] = mapped_column(Integer)


class BillRead(MaskedRead):
    masks = Bill
    id: int
    name: str
    vendor: str
    amount: Decimal | None = None
    currency: str | None = None


class BillRepository(Repository[Bill]):
    model = Bill
    list_fields = ("name", "vendor", "amount", "currency")
    money_fields = ("amount",)
    money_currency = "currency"
    groupable = ("vendor", "currency")
    default_sort = ("name",)


class BillService(ReadOnlyService):
    repo_cls = BillRepository
    read_schema = BillRead
    read_permission = "mt.read"
    resource = Resource(path="/bills", export=True)


class BillsByDesk(RollupService):
    records = BillService
    tree = Desk
    filed = "desk_id"
    split = ("currency", ("CAD", "USD"))


class Keys(PermissionDefinitionProvider):
    def define(self, ctx):
        ctx.group("mt", "Bills").add("mt.read", "View bills")


def build() -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = Header(default="")) -> Actor:
        async with holder["app"].session_factory() as s:
            return await identity.principal_by_login(s, x_login)

    app = BaseApp(name="money", database_url=ASYNC_URL, audit_model=AuditRow, actor=current_actor,
                  grants=identity.grants, network=NETWORK, environ={},
                  modules=[identity.MODULE, ModuleDef(name="mt", permissions=Keys(), services=(BillService,),
                                     routers=(lambda get_uow: rollup_router(BillsByDesk, uow=get_uow,
                                                                            prefix="/bills-by-desk"),))])
    holder["app"] = app
    return app


BILLS = [("B1", "Acme", "100.00", "CAD"), ("B2", "Acme", "50.25", "USD"), ("B3", "Bolt", "20.00", "CAD")]


@pytest_asyncio.fixture
async def http(identity_tables, clean):  # noqa: F811
    a = build()
    async with a.engine.begin() as c:
        await c.run_sync(lambda sc: MBase.metadata.drop_all(sc))
        await c.run_sync(lambda sc: MBase.metadata.create_all(sc))
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        roles = {k: await ensure_role(s, d, k, ["mt.read"]) for k in ("plain", "no_amount", "no_currency")}
        await ensure_user(s, "pia", "Pia Plain", roles=["plain"])
        await ensure_user(s, "noa", "Noa No amount", roles=["no_amount"])
        await ensure_user(s, "noc", "Noc No currency", roles=["no_currency"])
        await s.flush()
        s.add_all([FieldAccessLevel(role_ref=roles["no_amount"].id, record_type=T, field="amount", level="hidden"),
                   FieldAccessLevel(role_ref=roles["no_currency"].id, record_type=T, field="currency", level="hidden")])
        s.add_all(Bill(name=n, vendor=v, amount=Decimal(amt), currency=cur, desk_id=1, created_by_name="seed")
                  for n, v, amt, cur in BILLS)
        s.add(Desk(id=1, parent_id=None, path="/1/", depth=1, name="North"))
        await uow.commit()
    async with AsyncClient(transport=ASGITransport(app=a.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c
    await a.engine.dispose()
    df.use_scope_policy(df.Unrestricted())


async def bills(http, login: str, **params):
    r = await http.get(f"{P}/bills", params=params, headers=who(login))
    assert r.status_code == 200, r.text
    return r


async def test_a_plain_reader_gets_the_amounts_per_currency(http):
    r = await bills(http, "pia")
    assert r.json()["totals"] == [{"currency": "CAD", "count": 2, "sums": {"amount": "120.00"}, "withheld": None},
                                  {"currency": "USD", "count": 1, "sums": {"amount": "50.25"}, "withheld": None}]


async def test_a_hidden_amount_is_neither_summed_nor_named(http):
    r = await bills(http, "noa")
    assert "amount" not in r.text and "120.00" not in r.text and "50.25" not in r.text
    assert all(t["sums"] == {} for t in r.json()["totals"])
    g = await bills(http, "noa", group="vendor")
    assert "amount" not in g.text and "120.00" not in g.text and "100.00" not in g.text


async def test_a_hidden_currency_is_not_told_by_the_totals_and_no_amounts_of_mixed_currencies_are_added(http):
    r = await bills(http, "noc")
    assert "CAD" not in r.text and "USD" not in r.text, r.json()["totals"]  # deny: no row, no total names it
    words = "Not totalled: you do not see the currency of these amounts"
    assert r.json()["totals"] == [{"currency": None, "count": 3, "sums": {}, "withheld": {"amount": words}}]
    assert "170.25" not in r.text  # never CAD + USD as one number
    g = await bills(http, "noc", group="vendor")
    assert "CAD" not in g.text and "USD" not in g.text
    acme = next(x for x in g.json()["groups"] if x["key"] == ["Acme"])
    assert acme["totals"] == [{"currency": None, "count": 2, "sums": {}, "withheld": {"amount": words}}]
    p = await bills(http, "pia", group="vendor")  # admit: the plain reader's groups, per currency
    acme = next(x for x in p.json()["groups"] if x["key"] == ["Acme"])
    assert [(t["currency"], t["sums"]) for t in acme["totals"]] == [("CAD", {"amount": "100.00"}),
                                                                     ("USD", {"amount": "50.25"})]


async def test_a_currency_seen_only_in_part_counts_as_unseen(http, monkeypatch):
    # Masked is a level only of a sensitive path (the sensitive kinds are words, never a currency today); the rule is
    # held all the same, with the plan as it would read.
    monkeypatch.setattr(BillRepository, "_plan", lambda self: {"currency": "masked"})
    monkeypatch.setattr("uniops_base.repository.whole_value_only", lambda model, plan: {"currency"})
    r = await bills(http, "pia")
    assert "CAD" not in r.text.split('"totals"')[1] and r.json()["totals"][0]["withheld"] == {
        "amount": "Not totalled: you do not see the currency of these amounts"}


@pytest.mark.parametrize(("asked", "said"), [
    ({"filter": "currency:eq:CAD"}, "cannot filter on 'currency'"), ({"sort": "currency"}, "cannot sort on 'currency'"),
    ({"group": "currency"}, "cannot group by 'currency'")])
async def test_a_hidden_currency_is_not_filtered_sorted_or_grouped_by(http, asked, said):
    r = await http.get(f"{P}/bills", params=asked, headers=who("noc"))
    assert r.status_code == 422 and r.json()["error"]["message"] == said  # deny: as a field the list does not have
    assert "currency" not in r.json()["error"]["details"]["allowed"]
    await bills(http, "pia", **asked)  # admit


async def test_the_lists_own_sort_does_not_order_by_a_hidden_currency(http, monkeypatch):
    monkeypatch.setattr(BillRepository, "default_sort", ("-currency", "name"))
    names = lambda r: [x["name"] for x in r.json()["items"]]  # noqa: E731
    assert names(await bills(http, "noc")) == ["B1", "B2", "B3"]  # deny: the order would tell which bill is in USD
    assert names(await bills(http, "pia")) == ["B2", "B1", "B3"]  # admit
    meta = lambda r: r.json()["default_sort"]  # noqa: E731
    assert meta(await http.get(f"{P}/bills/meta", headers=who("noc"))) == ["name"]
    assert meta(await http.get(f"{P}/bills/meta", headers=who("pia"))) == ["-currency", "name"]


async def test_meta_does_not_name_a_hidden_currency_beside_the_amount(http):
    r = await http.get(f"{P}/bills/meta", headers=who("noc"))
    [amount] = [f for f in r.json()["fields"] if f["name"] == "amount"]
    assert amount["money"] is True and amount["currency_field"] is None  # deny
    assert "currency" not in [f["name"] for f in r.json()["fields"]]
    r = await http.get(f"{P}/bills/meta", headers=who("pia"))
    assert [f["currency_field"] for f in r.json()["fields"] if f["name"] == "amount"] == ["currency"]  # admit


async def test_an_exported_amount_does_not_bring_its_hidden_currency(http):
    async def file(login: str) -> str:
        r = await http.get(f"{P}/bills/export.csv", params={"columns": "name,amount"}, headers=who(login))
        assert r.status_code == 200, r.text
        return r.text
    noc, pia = await file("noc"), await file("pia")
    assert "CAD" not in noc and "Currency" not in noc and "100.00" in noc  # deny: the column is not added
    assert "Currency" in pia and "CAD" in pia and "USD" in pia  # admit: the amount brings its currency


async def test_the_roll_up_does_not_split_by_a_hidden_currency(http):
    level = lambda login, **q: http.get(f"{P}/bills-by-desk", params=q, headers=who(login))  # noqa: E731
    r = await level("noc")
    assert r.status_code == 200 and r.json()["total"] == {"count": 3, "sums": {}}  # deny: counted, not split
    assert "CAD" not in r.text and "currency" not in r.text
    assert (await level("noc", filter="currency:eq:USD")).status_code == 422
    r = await level("pia")  # admit
    assert r.json()["split_field"] == "currency"
    assert r.json()["rows"][0]["split"] == [{"value": "CAD", "count": 2}, {"value": "USD", "count": 1}]


def test_a_roll_up_never_sums_an_amount_with_a_currency():
    with pytest.raises(TypeError, match="not summable without a currency on BillRepository"):
        type("Bad", (RollupService,), {"records": BillService, "tree": Desk, "filed": "desk_id", "sums": ("amount",)})
