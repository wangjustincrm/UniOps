"""Orders filed under the customer tree and the geography tree, and their online buyer (app/services/customer_tree.py,
design step 3). Synthetic data only: no real name, email or address (customers are personal data)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.db.session import SESSION_OPTIONS
from app.models.config import Partner
from app.models.customers import Customer, CustomerNode, Place
from app.models.orders import Order
from app.models.records import AuditRecord
from app.platform.actors import SYSTEM_ACTOR
from app.platform.audit import AuditTrail
from app.platform.events import RecordCreated, RecordEvent, RecordUpdated
from app.platform.tree import move, path_problems
from app.platform.uow import UnitOfWorkFactory
from app.services.config.customer_tree import file_order, get_or_create, key_of, province_of, seed, wire

T0 = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)
PARTNERS = (("RET", "Retailer One", "TRUECOMMERCE"), ("WEB", "Web Store", "SHOPIFY"), ("HAND", "By Hand", "MANUAL"))


@pytest_asyncio.fixture
async def trees(db_engine):
    async with db_engine.begin() as c:
        await c.execute(sa.text("TRUNCATE sales_orders, sales_customers, sales_customer_nodes, sales_places, sales_partners, "
                                "sales_audit RESTART IDENTITY CASCADE"))
    factory = UnitOfWorkFactory(async_sessionmaker(db_engine, **SESSION_OPTIONS), audit=AuditTrail(AuditRecord))
    wire(factory)
    async with factory(SYSTEM_ACTOR) as u:
        for code, name, channel in PARTNERS:
            u.session.add(Partner(code=code, name=name, abbrev=code, channel=channel, settlement_mode="PREPAID",
                                  sending_mode="AUTOMATIC", delay_minutes=0, invoice_method="NONE",
                                  dc_routing_required=False, version=1))
        await u.session.flush()
        await seed(u.session)
        await u.commit()
    return factory


def _order(n: int, partner="RET", source="EDI_850", ship_to=None, contact=None, bill_to=None):
    return Order(partner_code=partner, source_type=source, source_order_id=f"t{n}", fulfillment_status="Pending",
                 invoice_status="Pending", first_received_at=T0, version=1, ship_to=ship_to, contact=contact,
                 bill_to=bill_to)


def _retail(gln, city, prov="ON", name="DC"):
    return {"gln": gln, "city": city, "province": prov, "country": "CA", "name": name}


def _online(city, prov_code="ON", country="CA"):
    return {"city": city, "province_code": prov_code, "country_code": country, "name": "Test Buyer"}


async def _make(trees, *orders) -> list[int]:
    async with trees(SYSTEM_ACTOR) as u:
        for o in orders:
            u.session.add(o)
        await u.commit()
        return [o.id for o in orders]


async def _chain(s, model, node_id) -> list[tuple[str, str]]:
    """(kind, name) from the root down to the node."""
    node = await s.get(model, node_id)
    ids = [int(i) for i in node.path.strip("/").split("/")]
    rows = {r.id: r for r in (await s.execute(select(model).where(model.id.in_(ids)))).scalars()}
    return [(rows[i].kind, rows[i].name) for i in ids]


def test_names_are_matched_without_accents_case_or_extra_spaces():
    assert key_of("  MONTRÉAL ") == key_of("montreal") == "montreal"
    assert key_of("Rocky View  #44") == "rocky view #44"
    assert key_of("Calgary") != key_of("Calgary North")


@pytest.mark.parametrize(("ship_to", "code"), [
    ({"province": "ON", "country": "CA"}, "ON"), ({"province_code": "qc", "country_code": "CA"}, "QC"),
    ({"province": "Ontario"}, "ON"), ({"province": "Québec", "country": "Canada"}, "QC"),
    ({"province_code": "BJ", "country_code": "CN"}, None), ({"province_code": "?", "country_code": "CA"}, None),
    ({"province": "ON", "country": "US"}, None), ({}, None), (None, None)])
def test_only_the_13_provinces_count(ship_to, code):
    assert province_of(ship_to) == code


async def test_a_retailer_s_dc_is_filed_under_account_province_city_and_its_place_is_the_city(trees):
    (oid,) = await _make(trees, _order(1, ship_to=_retail("1000000000001", "MISSISSAUGA")))
    async with trees(SYSTEM_ACTOR) as u:
        o = await u.session.get(Order, oid)
        assert o.classified_by == "auto" and o.customer_id is None
        assert await _chain(u.session, CustomerNode, o.customer_node_id) == [
            ("channel", "Retail EDI"), ("account", "Retailer One"), ("province", "Ontario"), ("city", "MISSISSAUGA"),
            ("location", "DC")]
        assert await _chain(u.session, Place, o.place_id) == [
            ("country", "Canada"), ("province", "Ontario"), ("city", "MISSISSAUGA")]
        dc = await u.session.get(CustomerNode, o.customer_node_id)
        assert (dc.gln, dc.place_id, dc.auto_created) == ("1000000000001", o.place_id, True)
        assert await path_problems(u.session, CustomerNode) == [] and await path_problems(u.session, Place) == []


async def test_the_same_dc_and_city_spelled_otherwise_are_one_node_each(trees):
    ids = await _make(trees, _order(1, ship_to=_retail("1000000000001", "MISSISSAUGA")),
                      _order(2, ship_to=_retail("1000000000001", "Mississauga")),
                      _order(3, ship_to=_retail("1000000000002", "mississauga ", name="DC 2")))
    async with trees(SYSTEM_ACTOR) as u:
        orders = [await u.session.get(Order, i) for i in ids]
        assert orders[0].customer_node_id == orders[1].customer_node_id != orders[2].customer_node_id
        assert len({o.place_id for o in orders}) == 1
        cities = (await u.session.execute(select(func.count()).select_from(Place).where(Place.kind == "city"))).scalar_one()
        assert cities == 1
        assert (await u.session.get(Place, orders[0].place_id)).name == "MISSISSAUGA"  # the first spelling seen


async def test_a_dc_a_person_moved_stays_where_they_put_it(trees):
    (first,) = await _make(trees, _order(1, ship_to=_retail("1000000000001", "Calgary", "AB")))
    async with trees(SYSTEM_ACTOR) as u:
        dc = (await u.session.get(Order, first)).customer_node_id
        account = (await u.session.execute(select(CustomerNode).where(CustomerNode.kind == "account"))).scalar_one()
        banner = await get_or_create(u.session, CustomerNode, account.id, "banner", "Banner A")
        prov = await get_or_create(u.session, CustomerNode, banner.id, "province", "Alberta", match_key="ab", code="AB")
        city = await get_or_create(u.session, CustomerNode, prov.id, "city", "Calgary")
        await move(u.session, CustomerNode, dc, city.id)  # a person puts the DC under its banner
        await u.commit()
    (second,) = await _make(trees, _order(2, ship_to=_retail("1000000000001", "Calgary", "AB")))
    async with trees(SYSTEM_ACTOR) as u:
        assert (await u.session.get(Order, second)).customer_node_id == dc
        assert await _chain(u.session, CustomerNode, dc) == [
            ("channel", "Retail EDI"), ("account", "Retailer One"), ("banner", "Banner A"), ("province", "Alberta"),
            ("city", "Calgary"), ("location", "DC")]


async def test_an_online_order_is_filed_by_province_and_city_and_its_buyer_found_by_email(trees):
    ids = await _make(
        trees,
        _order(1, "WEB", "SHOPIFY", _online("Montréal", "QC"), {"email": "Buyer.One@example.test", "phone": "555-0100",
                                                                  "customer_id": 9001}),
        _order(2, "WEB", "SHOPIFY", _online("MONTREAL", "QC"), {"email": "buyer.one@EXAMPLE.test"}))
    async with trees(SYSTEM_ACTOR) as u:
        a, b = [await u.session.get(Order, i) for i in ids]
        assert a.customer_id == b.customer_id is not None and a.customer_node_id == b.customer_node_id
        assert await _chain(u.session, CustomerNode, a.customer_node_id) == [
            ("channel", "Online D2C"), ("account", "Web Store"), ("province", "Quebec"), ("city", "Montréal")]
        c = await u.session.get(Customer, a.customer_id)
        assert (c.email, c.name, c.phone, c.shopify_customer_id) == ("buyer.one@example.test", "Test Buyer", "555-0100", "9001")
        assert (await u.session.execute(select(func.count()).select_from(Customer))).scalar_one() == 1


@pytest.mark.parametrize("ship_to", [_online("Beijing", "BJ", "CN"), _online("Somewhere", "?"), {"city": "No Province"}, None])
async def test_an_order_from_an_unknown_province_or_abroad_stays_at_its_account_with_no_place(trees, ship_to):
    (oid,) = await _make(trees, _order(1, "WEB", "SHOPIFY", ship_to))
    async with trees(SYSTEM_ACTOR) as u:
        o = await u.session.get(Order, oid)
        assert o.place_id is None and o.classified_by == "auto"
        assert (await u.session.get(CustomerNode, o.customer_node_id)).kind == "account"
        provinces = (await u.session.execute(select(func.count()).select_from(Place).where(Place.kind == "province"))).scalar_one()
        assert provinces == 13  # never a new one
    (ok,) = await _make(trees, _order(2, "WEB", "SHOPIFY", _online("Toronto")))  # the admission half
    async with trees(SYSTEM_ACTOR) as u:
        assert (await u.session.get(Order, ok)).place_id is not None


async def test_a_manual_order_goes_under_direct_manual_and_has_no_online_buyer(trees):
    (oid,) = await _make(trees, _order(1, "HAND", "MANUAL", {"city": "Regina", "province": "SK", "country": "CA"},
                                       {"email": "someone@example.test"}))
    async with trees(SYSTEM_ACTOR) as u:
        o = await u.session.get(Order, oid)
        assert o.customer_id is None
        assert (await _chain(u.session, CustomerNode, o.customer_node_id))[0] == ("channel", "Direct / Manual")


async def test_a_partner_whose_channel_is_not_seeded_is_left_unfiled(trees):
    async with trees(SYSTEM_ACTOR) as u:
        root = (await u.session.execute(select(CustomerNode).where(CustomerNode.match_key == "online-d2c"))).scalar_one()
        await u.session.delete(root)
        await u.commit()
    (oid,) = await _make(trees, _order(1, "WEB", "SHOPIFY", _online("Toronto")))
    async with trees(SYSTEM_ACTOR) as u:
        o = await u.session.get(Order, oid)
        assert o.customer_node_id is None and o.place_id is not None  # geography still known
        assert (await u.session.execute(select(func.count()).select_from(CustomerNode).where(
            CustomerNode.kind == "channel"))).scalar_one() == 2  # no channel is made


async def test_an_order_a_person_filed_is_not_filed_again(trees):
    (oid,) = await _make(trees, _order(1, ship_to=_retail("1000000000001", "Toronto")))
    async with trees(SYSTEM_ACTOR) as u:
        o = await u.session.get(Order, oid)
        account = (await u.session.execute(select(CustomerNode).where(CustomerNode.kind == "account"))).scalar_one()
        o.customer_node_id, o.classified_by = account.id, "person"
        await u.commit()
    async with trees(SYSTEM_ACTOR) as u:
        o = await u.session.get(Order, oid)
        o.ship_to = _retail("1000000000009", "Ottawa")  # a change that would file it elsewhere
        await u.commit()
    async with trees(SYSTEM_ACTOR) as u:
        o = await u.session.get(Order, oid)
        assert o.customer_node_id == account.id and o.classified_by == "person"
    # The admission half: an auto-filed order follows the same change.
    (other,) = await _make(trees, _order(2, ship_to=_retail("1000000000001", "Toronto")))
    async with trees(SYSTEM_ACTOR) as u:
        o = await u.session.get(Order, other)
        o.ship_to = _retail("1000000000009", "Ottawa")
        await u.commit()
    async with trees(SYSTEM_ACTOR) as u:
        o = await u.session.get(Order, other)
        assert (await u.session.get(CustomerNode, o.customer_node_id)).gln == "1000000000009"


async def test_filing_is_bookkeeping_no_version_no_updated_by_no_audit_no_event(trees, monkeypatch):
    import app.services.config.customer_tree as ct
    calls = []
    real = ct.file_order

    async def counting(s, o):
        calls.append(o.id)
        return await real(s, o)

    monkeypatch.setattr(ct, "file_order", counting)
    seen: list[RecordEvent] = []
    trees.handlers.on(RecordEvent, lambda e, u: _note(seen, e))
    (oid,) = await _make(trees, _order(1, ship_to=_retail("1000000000001", "Toronto")))
    assert calls == [oid]
    assert [e for e in seen if e.record_type == "sales.order" and isinstance(e, RecordUpdated)] == []
    async with trees(SYSTEM_ACTOR) as u:
        o = await u.session.get(Order, oid)
        assert o.customer_node_id is not None and o.classified_by == "auto"
        assert (o.version, o.updated_by_name) == (1, None)
        audit = (await u.session.execute(select(AuditRecord.action).where(
            AuditRecord.entity == "sales_orders", AuditRecord.entity_id == str(oid)))).scalars().all()
        assert audit == ["create"]  # the order's making; nothing for its filing
        o.notes = "a note"  # a change of another field files nothing again
        await u.commit()
    assert calls == [oid]


async def test_a_person_s_filing_is_an_audited_versioned_write(trees):
    (oid,) = await _make(trees, _order(1, ship_to=_retail("1000000000001", "Toronto")))
    async with trees(SYSTEM_ACTOR) as u:
        o = await u.session.get(Order, oid)
        account = (await u.session.execute(select(CustomerNode).where(CustomerNode.kind == "account"))).scalar_one()
        o.customer_node_id, o.classified_by = account.id, "person"
        await u.commit()
    async with trees(SYSTEM_ACTOR) as u:
        o = await u.session.get(Order, oid)
        assert (o.version, o.customer_node_id, o.classified_by) == (2, account.id, "person")
        rows = (await u.session.execute(select(AuditRecord).where(
            AuditRecord.entity == "sales_orders", AuditRecord.entity_id == str(oid), AuditRecord.action == "update"))).scalars().all()
        assert [sorted(r.after) for r in rows] == [["classified_by", "customer_node_id"]]


async def _note(seen, e):
    seen.append(e)


async def test_two_orders_naming_one_new_city_at_once_make_it_once(trees, db_engine):
    sessions = async_sessionmaker(db_engine, **SESSION_OPTIONS)
    async with sessions() as s:
        prov = (await s.execute(select(Place).where(Place.kind == "province", Place.code == "ON"))).scalar_one()
    one, two = trees(SYSTEM_ACTOR), trees(SYSTEM_ACTOR)
    u1, u2 = await one.__aenter__(), await two.__aenter__()
    try:
        a = await get_or_create(u1.session, Place, prov.id, "city", "Kingston")  # holds the tree's lock until commit
        second = asyncio.ensure_future(get_or_create(u2.session, Place, prov.id, "city", "KINGSTON"))
        await asyncio.sleep(0.3)
        assert not second.done()
        await u1.commit()
        b = await second  # looked for again under the lock: the first one's city
        await u2.commit()
        assert a.id == b.id
    finally:
        await one.__aexit__(None, None, None)
        await two.__aexit__(None, None, None)
    async with sessions() as s:
        assert (await s.execute(select(func.count()).select_from(Place).where(Place.match_key == "kingston"))).scalar_one() == 1


async def test_file_order_is_idempotent(trees):
    (oid,) = await _make(trees, _order(1, "WEB", "SHOPIFY", _online("Halifax", "NS"), {"email": "x@example.test"}))
    async with trees(SYSTEM_ACTOR) as u:
        o = await u.session.get(Order, oid)
        before = (o.customer_node_id, o.place_id, o.customer_id, o.version)
        await file_order(u.session, o)
        await u.commit()
    async with trees(SYSTEM_ACTOR) as u:
        o = await u.session.get(Order, oid)
        assert (o.customer_node_id, o.place_id, o.customer_id, o.version) == before


async def test_every_node_filing_makes_sits_where_its_kind_may(trees):
    from app.core.customer_tree import PLACE_UNDER, UNDER, may_sit_under
    await _make(trees, _order(1, ship_to=_retail("1000000000001", "Toronto")),
                _order(2, "WEB", "SHOPIFY", _online("Vancouver", "BC"), {"email": "y@example.test"}),
                _order(3, "HAND", "MANUAL", {"city": "Regina", "province": "SK", "country": "CA"}))
    async with trees(SYSTEM_ACTOR) as u:
        for model, rules in ((CustomerNode, UNDER), (Place, PLACE_UNDER)):
            rows = {r.id: r for r in (await u.session.execute(select(model))).scalars()}
            bad = [(r.kind, rows[r.parent_id].kind if r.parent_id else None) for r in rows.values()
                   if not may_sit_under(rules, r.kind, rows[r.parent_id].kind if r.parent_id else None)]
            assert bad == [], model.__name__
    assert not may_sit_under(UNDER, "location", "banner") and may_sit_under(UNDER, "province", "banner")


# The backfill (app/scripts/classify_orders.py): counts only; a dry run keeps nothing; --apply files and is idempotent.

async def test_the_backfill_dry_run_keeps_nothing_and_apply_files_once(trees, db_engine, monkeypatch):
    import json

    import app.scripts.classify_orders as script
    from app.scripts.base import ScriptArgs
    async with db_engine.begin() as c:  # orders written before sales37: not filed (raw rows, no handler)
        await c.execute(sa.text(
            "INSERT INTO sales_orders (partner_code, source_type, source_order_id, fulfillment_status, invoice_status, "
            "first_received_at, version, created_by_name, ship_to, contact, classified_by, customer_node_id) VALUES "
            "('RET', 'EDI_850', 'b1', 'Pending', 'Pending', now(), 1, 't', :r, NULL, NULL, NULL), "
            "('WEB', 'SHOPIFY', 'b2', 'Pending', 'Pending', now(), 1, 't', :o, :c, NULL, NULL), "
            "('WEB', 'SHOPIFY', 'b3', 'Pending', 'Pending', now(), 1, 't', :abroad, NULL, 'person', NULL)"),
            {"r": json.dumps(_retail("1000000000001", "Toronto")), "o": json.dumps(_online("Halifax", "NS")),
             "c": json.dumps({"email": "z@example.test"}), "abroad": json.dumps(_online("Beijing", "BJ", "CN"))})
    monkeypatch.setattr(script, "uow_factory", trees)

    dry = await script.main(ScriptArgs(()))
    assert dry["orders"] == {"orders filed": 2, "left: filed by a person": 1, "with a place": 2, "with a customer group": 2,
                             "with an online buyer": 1}
    assert dry["would make"]["customers"] == 1 and dry["would make"]["customer tree: location"] == 1
    out = json.dumps(dry)
    assert "example.test" not in out and "Toronto" not in out and "Halifax" not in out  # counts only
    async with trees(SYSTEM_ACTOR) as u:
        assert (await u.session.execute(select(func.count()).select_from(Order).where(Order.classified_by == "auto"))).scalar_one() == 0
        assert (await u.session.execute(select(func.count()).select_from(Customer))).scalar_one() == 0

    done = await script.main(ScriptArgs(("--apply",)))
    assert done["orders"]["orders filed"] == 2 and done["made"]["customers"] == 1
    again = await script.main(ScriptArgs(("--apply",)))
    assert again["made"] == {} and again["orders"]["orders filed"] == 2  # idempotent: nothing new
    async with trees(SYSTEM_ACTOR) as u:
        rows = dict((await u.session.execute(select(Order.source_order_id, Order.classified_by))).all())
        assert rows == {"b1": "auto", "b2": "auto", "b3": "person"}


async def test_a_buyer_who_changed_their_email_is_one_customer_and_the_order_is_saved(trees):
    ids = await _make(
        trees,
        _order(1, "WEB", "SHOPIFY", _online("Toronto"), {"email": "old@example.test", "customer_id": 77}),
        _order(2, "WEB", "SHOPIFY", _online("Toronto"), {"email": "new@example.test", "customer_id": 77}))
    async with trees(SYSTEM_ACTOR) as u:
        a, b = [await u.session.get(Order, i) for i in ids]
        assert a.customer_id == b.customer_id is not None
        assert (await u.session.execute(select(func.count()).select_from(Customer))).scalar_one() == 1


async def test_a_shopify_id_another_customer_holds_is_never_given_twice(trees):
    """Two rows by email (one with the id, one without): the second order's id stays on the first row."""
    ids = await _make(
        trees,
        _order(1, "WEB", "SHOPIFY", _online("Toronto"), {"email": "a@example.test", "customer_id": 5}),
        _order(2, "WEB", "SHOPIFY", _online("Toronto"), {"email": "b@example.test"}))
    async with trees(SYSTEM_ACTOR) as u:  # b's next order names a's id: it is found by the id, so it is a's
        o = await u.session.get(Order, ids[1])
        o.contact = {"email": "b@example.test", "customer_id": 5}
        await u.commit()
    async with trees(SYSTEM_ACTOR) as u:
        held = (await u.session.execute(select(Customer.email, Customer.shopify_customer_id).order_by(Customer.id))).all()
        assert held == [("a@example.test", "5"), ("b@example.test", None)]
    (third,) = await _make(trees, _order(3, "WEB", "SHOPIFY", _online("Toronto"), {"email": "c@example.test", "customer_id": 6}))
    async with trees(SYSTEM_ACTOR) as u:  # the admission half: a free id is kept on its new row
        c = await u.session.get(Customer, (await u.session.get(Order, third)).customer_id)
        assert c.shopify_customer_id == "6"


async def test_a_failing_filing_never_refuses_the_order_and_the_unit_goes_on(trees, monkeypatch, caplog):
    import app.services.config.customer_tree as ct
    real = ct.file_order

    async def failing(s, o):
        if o.source_order_id == "bad":
            await real(s, o)  # its writes happen, then it fails: they must be undone alone
            raise RuntimeError("boom")
        return await real(s, o)

    monkeypatch.setattr(ct, "file_order", failing)
    async with trees(SYSTEM_ACTOR) as u:
        bad = _order(1, "WEB", "SHOPIFY", _online("Toronto"), {"email": "bad@example.test"})
        bad.source_order_id = "bad"
        u.session.add(bad)
        await u.session.flush()
        await ct.on_order_event(RecordCreated(actor=SYSTEM_ACTOR, record_type="sales.order", record_id=str(bad.id),
                                              entity="sales_orders"), u)
        u.session.add(_order(2, ship_to=_retail("1000000000001", "Toronto")))  # the unit goes on
        await u.commit()
    assert "not filed: RuntimeError" in caplog.text and "bad@example.test" not in caplog.text
    async with trees(SYSTEM_ACTOR) as u:
        rows = {r.source_order_id: r for r in (await u.session.execute(select(Order))).scalars()}
        assert rows["bad"].customer_node_id is None and rows["bad"].customer_id is None  # saved, unfiled
        assert rows["t2"].customer_node_id is not None  # the other one: filed
        assert (await u.session.execute(select(func.count()).select_from(Customer))).scalar_one() == 0  # undone


async def test_a_customer_s_audit_rows_name_the_personal_fields_but_never_their_values(trees):
    (oid,) = await _make(trees, _order(1, "WEB", "SHOPIFY", _online("Toronto"),
                                       {"email": "pii@example.test", "phone": "555-0199", "customer_id": 31}))
    async with trees(SYSTEM_ACTOR) as u:
        cid = (await u.session.get(Order, oid)).customer_id
        c = await u.session.get(Customer, cid)
        c.phone = "555-0200"
        await u.commit()
    async with trees(SYSTEM_ACTOR) as u:
        rows = (await u.session.execute(select(AuditRecord).where(AuditRecord.entity == "sales_customers",
                                                                  AuditRecord.entity_id == str(cid)).order_by(AuditRecord.id))).scalars().all()
    text_ = repr([(r.before, r.after) for r in rows])
    assert "pii@example.test" not in text_ and "555-0199" not in text_ and "555-0200" not in text_ and "Test Buyer" not in text_
    made, changed = rows[0].after, rows[1]
    assert made["email"] == made["name"] == made["phone"] == "[redacted]"
    assert made["shopify_customer_id"] == "31"  # the admission half: a field that is not personal keeps its value
    assert changed.before == {"phone": "[redacted]"} and changed.after == {"phone": "[redacted]"}


def test_the_app_s_own_factory_files_orders():
    from app.core.deps import uow_factory
    from app.services.config.customer_tree import on_order_event
    made = RecordCreated(actor=SYSTEM_ACTOR, record_type="sales.order", record_id="1", entity="sales_orders")
    assert on_order_event in uow_factory.handlers.handlers_for(made)
    upd = RecordUpdated(actor=SYSTEM_ACTOR, record_type="sales.order", record_id="1", entity="sales_orders", fields=("ship_to",))
    assert on_order_event in uow_factory.handlers.handlers_for(upd)
