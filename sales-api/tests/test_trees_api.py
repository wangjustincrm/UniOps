"""Sales' trees over HTTP (platform tree_api + services/trees.py, design step 3 P2) and an order's filing by a person.
Synthetic data only. Every refusal is paired with its admission."""
from __future__ import annotations

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy import select

from app.models.config import Partner
from app.models.customers import CustomerNode, Place
from app.models.orders import Order
from app.models.records import AuditRecord
from app.platform.actors import SYSTEM_ACTOR
from app.services.config.customer_tree import seed, wire
from tests.conftest import make_token
from tests.test_orders import env  # noqa: F401 — a fixture
from tests.test_orders_api import GRANTS, api  # noqa: F401 — api is a fixture

T = "/api/v1/trees/customer-groups"
P = "/api/v1/trees/places"


def who(role: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(role)}"}


@pytest_asyncio.fixture
async def trees(api, db_engine, monkeypatch):  # noqa: F811
    async with db_engine.begin() as c:
        await c.execute(sa.text("TRUNCATE sales_customer_nodes, sales_places, sales_customers RESTART IDENTITY CASCADE"))
    wire(api.env.factory)
    async with api.env.factory(SYSTEM_ACTOR) as u:
        await seed(u.session)
        await u.commit()
    monkeypatch.setitem(GRANTS, "reader", {"sales.read"})
    monkeypatch.setitem(GRANTS, "cfg", {"sales.read", "sales.config"})
    monkeypatch.setitem(GRANTS, "op", {"sales.read", "sales.order.operate"})
    monkeypatch.setitem(GRANTS, "nothing", set())
    return api


async def _id(api, model, **by) -> int:  # noqa: F811
    async with api.env.factory.session_factory() as s:
        return (await s.execute(select(model.id).filter_by(**by))).scalar_one()


async def _add(api, parent, kind, name, code=None, role="cfg", ref=None):  # noqa: F811
    body = {"parent_id": parent, "kind": kind, "name": name, "code": code, **({"ref": ref} if ref is not None else {})}
    return await api.post(T, json=body, headers=who(role))


async def _account(api, partner):  # noqa: F811
    """The partner's account under its channel (a person adds it: as the filing would make it)."""
    channel = {"WMT": "retail-edi", "LBL": "retail-edi", "SOB": "retail-edi", "SHOP": "online-d2c", "MAN": "direct-manual"}[partner]
    r = await _add(api, await _id(api, CustomerNode, match_key=channel), "account", None, ref=partner)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _province(api, account, code="ON"):  # noqa: F811
    r = await _add(api, account, "province", None, code)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_a_tree_is_read_level_by_level_with_counts_and_its_rules(trees):
    r = await trees.get(f"{T}/children", headers=who("reader"))
    assert r.status_code == 200 and [n["name"] for n in r.json()] == ["Direct / Manual", "Online D2C", "Retail EDI"]
    assert all(n["kind"] == "channel" and n["child_count"] == 0 for n in r.json())
    canada = await _id(trees, Place, kind="country")
    r = await trees.get(f"{P}/children", params={"parent": canada}, headers=who("reader"))
    assert len(r.json()) == 13 and r.json()[0]["kind"] == "province"
    assert (await trees.get(f"{P}/children", headers=who("reader"))).json()[0]["child_count"] == 13
    rules = (await trees.get(f"{T}/rules", headers=who("reader"))).json()
    assert rules["kinds"]["city"] == ["province"] and rules["kinds"]["channel"] == [""] and rules["reserved"] == ["channel"]
    assert rules["refs"]["location"] == {"label": "GLN", "options": None}
    assert {o["value"] for o in rules["refs"]["account"]["options"]} == {"SHOP", "WMT", "LBL", "SOB", "MAN"}
    assert (await trees.get(f"{T}/children", headers=who("nothing"))).status_code == 403


async def test_a_reader_cannot_change_a_tree_and_a_configurer_can(trees):
    retail = await _id(trees, CustomerNode, match_key="retail-edi")
    assert (await _add(trees, retail, "account", None, role="reader", ref="LBL")).status_code == 403
    r = await _add(trees, retail, "account", None, ref="LBL")
    assert r.status_code == 201 and r.json()["kind"] == "account" and r.json()["name"] == "Loblaws" and r.json()["depth"] == 2


async def test_a_kind_sits_only_where_it_may_and_a_channel_is_never_added(trees):
    retail = await _id(trees, CustomerNode, match_key="retail-edi")
    r = await _add(trees, retail, "city", "Nowhere")
    assert r.status_code == 422 and r.json()["error"]["code"] == "tree.kind_not_allowed"
    assert r.json()["error"]["details"]["allowed"] == ["province"]
    r = await _add(trees, None, "channel", "Wholesale")
    assert r.status_code == 422 and r.json()["error"]["code"] == "tree.kind_reserved"
    prov = await _province(trees, await _account(trees, "LBL"))
    assert (await _add(trees, prov, "city", "Toronto")).status_code == 201  # the admission half


async def test_an_account_is_a_partner_s_and_a_location_a_gln_s(trees):
    retail = await _id(trees, CustomerNode, match_key="retail-edi")
    r = await _add(trees, retail, "account", "Someone")
    assert r.status_code == 422 and r.json()["error"]["code"] == "tree.ref_required"
    assert (await _add(trees, retail, "account", None, ref="NOPE")).json()["error"]["code"] == "tree.ref_unknown"
    await _account(trees, "SOB")
    r = await _add(trees, retail, "account", None, ref="SOB")
    assert r.status_code == 409 and r.json()["error"]["code"] == "tree.duplicate"  # one account per partner
    city = (await _add(trees, await _province(trees, await _account(trees, "LBL")), "city", "Pickering")).json()["id"]
    r = await _add(trees, city, "location", "DC Pickering")
    assert r.status_code == 422 and r.json()["error"]["code"] == "tree.ref_required"
    r = await _add(trees, city, "location", None, ref="2000000000001")
    assert r.status_code == 201 and r.json()["name"] == "2000000000001"


async def test_a_hand_added_account_and_location_are_where_the_next_order_is_filed(trees):
    manual = await _account(trees, "MAN")
    walmart = await _account(trees, "WMT")
    city = (await _add(trees, await _province(trees, walmart, "AB"), "city", "Calgary")).json()["id"]
    dc = (await _add(trees, city, "location", "Calgary DC", ref="1000000000001")).json()["id"]
    await _orders(trees)  # u0: Walmart, GLN 1000000000001
    async with trees.env.factory(SYSTEM_ACTOR) as u:
        u.session.add(Order(partner_code="MAN", source_type="MANUAL", source_order_id="m1", fulfillment_status="Pending",
                            invoice_status="Pending", first_received_at=sa.func.now(), version=1,
                            ship_to={"city": "Regina", "province": "SK", "country": "CA"}))
        await u.commit()
    async with trees.env.factory.session_factory() as s:
        assert (await s.execute(select(Order.customer_node_id).where(Order.source_order_id == "u0"))).scalar_one() == dc
        node = await s.get(CustomerNode, (await s.execute(select(Order.customer_node_id).where(Order.source_order_id == "m1"))).scalar_one())
        assert node.path.startswith(f"/{await _id(trees, CustomerNode, match_key='direct-manual')}/{manual}/")
        assert (await s.execute(select(sa.func.count()).select_from(CustomerNode).where(CustomerNode.kind == "account",
                                                                                         CustomerNode.partner_code.in_(["MAN", "WMT"])))).scalar_one() == 2


async def test_a_name_twice_under_one_parent_is_refused_under_another_admitted(trees):
    on = await _province(trees, await _account(trees, "LBL"))
    qc = await _province(trees, await _account(trees, "SOB"), "QC")
    assert (await _add(trees, on, "city", "Kingston")).status_code == 201
    r = await _add(trees, on, "city", "  KINGSTON ")
    assert r.status_code == 409 and r.json()["error"]["code"] == "tree.duplicate"
    assert r.json()["error"]["details"] == {"parent_id": on, "kind": "city"}
    assert (await _add(trees, qc, "city", "Kingston")).status_code == 201


async def test_search_finds_names_with_their_paths_and_takes_percent_as_a_plain_character(trees):
    account = await _account(trees, "LBL")
    await _add(trees, account, "banner", "50% Stores")
    await _add(trees, account, "banner", "Plain Stores")
    r = await trees.get(f"{T}/search", params={"q": "%"}, headers=who("reader"))
    assert [n["name"] for n in r.json()] == ["50% Stores"]
    assert [p["name"] for p in r.json()[0]["path"]] == ["Retail EDI", "Loblaws", "50% Stores"]
    assert [n["name"] for n in (await trees.get(f"{T}/search", params={"q": "stores"}, headers=who("reader"))).json()] == [
        "50% Stores", "Plain Stores"]  # the admission half: the word itself finds both
    assert (await trees.get(f"{T}/search", params={"q": "x" * 101}, headers=who("reader"))).status_code == 422
    ids = [n["id"] for n in (await trees.get(f"{T}/search", params={"q": "stores"}, headers=who("reader"))).json()]
    paths = (await trees.get(f"{T}/paths", params={"ids": ",".join(map(str, ids))}, headers=who("reader"))).json()
    assert [p["name"] for p in paths[str(ids[0])]] == ["Retail EDI", "Loblaws", "50% Stores"]
    assert (await trees.get(f"{T}/paths", params={"ids": str(2**31)}, headers=who("reader"))).status_code == 422


async def test_a_move_follows_the_rules_and_never_under_itself(trees):
    acme = await _account(trees, "LBL")
    banner = (await _add(trees, acme, "banner", "Banner")).json()["id"]
    prov = await _province(trees, acme)
    r = await trees.post(f"{T}/{acme}/move", json={"parent_id": banner}, headers=who("cfg"))
    assert r.status_code == 422  # an account under a banner: not allowed (and below itself)
    r = await trees.post(f"{T}/{prov}/move", json={"parent_id": banner}, headers=who("cfg"))
    assert r.status_code == 200 and r.json()["depth"] == 4  # a province may sit under a banner
    assert (await trees.post(f"{T}/{prov}/move", json={"parent_id": banner}, headers=who("reader"))).status_code == 403


async def test_archive_waits_for_what_is_below_and_reviewed_clears_the_mark(trees):
    retail = await _id(trees, CustomerNode, match_key="retail-edi")
    acme = await _account(trees, "LBL")
    prov = await _province(trees, acme)
    r = await trees.post(f"{T}/{acme}/deactivate", headers=who("cfg"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "tree.has_children"
    assert (await trees.post(f"{T}/{prov}/deactivate", headers=who("cfg"))).json()["active"] is False
    assert (await trees.post(f"{T}/{acme}/deactivate", headers=who("cfg"))).json()["active"] is False
    r = await trees.post(f"{T}/{prov}/activate", headers=who("cfg"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "tree.parent_inactive"
    async with trees.env.factory(SYSTEM_ACTOR) as u:
        n = await u.session.get(CustomerNode, retail)
        n.auto_created = True
        await u.commit()
    found = (await trees.get(f"{T}/search", params={"auto_created": "true"}, headers=who("reader"))).json()
    assert [x["id"] for x in found] == [retail]
    assert (await trees.post(f"{T}/{retail}/reviewed", headers=who("cfg"))).json()["auto_created"] is False
    assert (await trees.get(f"{T}/search", params={"auto_created": "true"}, headers=who("reader"))).json() == []


async def test_a_province_a_person_adds_is_the_one_the_next_order_is_filed_under(trees):
    prov = await _province(trees, await _account(trees, "SHOP"), "QC")
    async with trees.env.factory(SYSTEM_ACTOR) as u:
        u.session.add(Order(partner_code="SHOP", source_type="SHOPIFY", source_order_id="q1", fulfillment_status="Pending",
                            invoice_status="Pending", first_received_at=sa.func.now(), version=1,
                            ship_to={"province_code": "QC", "country_code": "CA"}))
        await u.commit()
    async with trees.env.factory.session_factory() as s:
        assert (await s.execute(select(Order.customer_node_id).where(Order.source_order_id == "q1"))).scalar_one() == prov


# Orders under a node (`under`), and filed by a person.

async def _orders(api):  # noqa: F811
    """Two retail orders in two DCs of one account, one online order; filed by the derivation."""
    async with api.env.factory(SYSTEM_ACTOR) as u:
        for i, (partner, src, ship) in enumerate((
                ("WMT", "EDI_850", {"gln": "1000000000001", "city": "Calgary", "province": "AB", "country": "CA", "name": "DC 1"}),
                ("WMT", "EDI_850", {"gln": "1000000000002", "city": "Toronto", "province": "ON", "country": "CA", "name": "DC 2"}),
                ("SHOP", "SHOPIFY", {"city": "Halifax", "province_code": "NS", "country_code": "CA"}))):
            u.session.add(Order(partner_code=partner, source_type=src, source_order_id=f"u{i}", fulfillment_status="Pending",
                                invoice_status="Pending", first_received_at=sa.func.now(), version=1, ship_to=ship))
        await u.commit()


async def test_orders_under_a_node_and_its_path_in_the_list(trees):
    await _orders(trees)
    walmart = await _id(trees, CustomerNode, partner_code="WMT")
    alberta = await _id(trees, Place, kind="province", code="AB")
    rows = (await trees.get("/api/v1/orders", params={"filter": f"customer_group:under:{walmart}", "page_size": 50},
                            headers=who("reader"))).json()["items"]
    assert sorted(r["source_order_id"] for r in rows) == ["u0", "u1"]
    rows = (await trees.get("/api/v1/orders", params={"filter": f"place:under:{alberta}"}, headers=who("reader"))).json()["items"]
    assert [r["source_order_id"] for r in rows] == ["u0"]
    assert rows[0]["customer_group"] == "Retail EDI › Walmart › Alberta › Calgary › DC 1"
    assert rows[0]["place"] == "Canada › Alberta › Calgary"
    rows = (await trees.get("/api/v1/orders", params={"filter": "customer_group:is_null:", "page_size": 50},
                            headers=who("reader"))).json()["items"]
    assert "u0" not in [r["source_order_id"] for r in rows]
    r = await trees.get("/api/v1/orders", params={"filter": "customer_group:under:abc"}, headers=who("reader"))
    assert r.status_code == 422
    r = await trees.get("/api/v1/orders", params={"filter": "partner_name:under:1"}, headers=who("reader"))
    assert r.status_code == 422  # not a tree field: refused
    meta = {f["name"]: f for f in (await trees.get("/api/v1/orders/meta", headers=who("reader"))).json()["fields"]}
    assert meta["customer_group"]["type"] == "tree" and meta["customer_group"]["tree"] == "sales.customer_node"
    assert meta["customer_group"]["operators"] == ["under", "is_null", "not_null"] and meta["place"]["tree"] == "sales.place"
    assert "customer_node_id" not in meta and "classified_by" not in meta


async def test_a_person_files_an_order_audited_and_versioned_and_gives_it_back(trees):
    await _orders(trees)
    oid = await _id(trees, Order, source_order_id="u2")
    online = await _id(trees, CustomerNode, match_key="online-d2c")
    ontario = await _id(trees, Place, kind="province", code="ON")
    body = {"customer_node_id": online, "place_id": ontario}
    assert (await trees.post(f"/api/v1/orders/{oid}/filing", params={"version": 1}, json=body, headers=who("reader"))).status_code == 403
    r = await trees.post(f"/api/v1/orders/{oid}/filing", params={"version": 1}, json=body, headers=who("op"))
    assert r.status_code == 200 and r.json() == {"id": oid, "version": 2, "customer_node_id": online, "place_id": ontario,
                                                  "classified_by": "person"}
    canada = await _id(trees, Place, kind="country")
    r = await trees.post(f"/api/v1/orders/{oid}/filing", params={"version": 2}, json={"place_id": canada}, headers=who("op"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "filing.place"  # a country is not a place to file at
    async with trees.env.factory.session_factory() as s:
        audit = (await s.execute(select(AuditRecord).where(AuditRecord.entity == "sales_orders", AuditRecord.entity_id == str(oid),
                                                           AuditRecord.action == "update"))).scalars().all()
    assert audit[-1].reason == "filed by hand" and audit[-1].after["classified_by"] == "person"
    async with trees.env.factory(SYSTEM_ACTOR) as u:  # a later change of the order: the person's filing stays
        o = await u.session.get(Order, oid)
        o.ship_to = {"city": "Victoria", "province_code": "BC", "country_code": "CA"}
        await u.commit()
    async with trees.env.factory.session_factory() as s:
        assert (await s.execute(select(Order.place_id).where(Order.id == oid))).scalar_one() == ontario
        version = (await s.execute(select(Order.version).where(Order.id == oid))).scalar_one()
    r = await trees.post(f"/api/v1/orders/{oid}/filing/automatic", params={"version": version}, headers=who("op"))
    assert r.status_code == 200 and r.json()["classified_by"] == "auto"
    bc = await _id(trees, Place, kind="province", code="BC")
    async with trees.env.factory.session_factory() as s:
        place = await s.get(Place, (await s.execute(select(Order.place_id).where(Order.id == oid))).scalar_one())
        assert place.parent_id == bc and place.name == "Victoria"
    async with trees.env.factory(SYSTEM_ACTOR) as u:  # and the next change keeps it automatic
        o = await u.session.get(Order, oid)
        o.ship_to = {"city": "Regina", "province_code": "SK", "country_code": "CA"}
        await u.commit()
    async with trees.env.factory.session_factory() as s:
        o = await s.get(Order, oid)
        assert o.classified_by == "auto" and (await s.get(Place, o.place_id)).name == "Regina"


@pytest.mark.parametrize("path", [f"{T}/children", f"{P}/search", f"{T}/rules"])
async def test_every_read_needs_sales_read(trees, path):
    assert (await trees.get(path, headers=who("nothing"))).status_code == 403
    assert (await trees.get(path, headers=who("reader"))).status_code == 200


async def test_a_filing_on_a_stale_version_is_the_usual_409(trees):
    await _orders(trees)
    oid = await _id(trees, Order, source_order_id="u2")
    online = await _id(trees, CustomerNode, match_key="online-d2c")
    r = await trees.post(f"/api/v1/orders/{oid}/filing", params={"version": 7}, json={"customer_node_id": online}, headers=who("op"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "entity.stale"
    r = await trees.post(f"/api/v1/orders/{oid}/filing", params={"version": 1}, json={"customer_node_id": online}, headers=who("op"))
    assert r.status_code == 200  # the version it has: admitted


# Review fixes (2026-12-01): a node's match key is set once; coded kinds; duplicates on move; code length and clearing.

async def _put(api, id_, body, role="cfg"):  # noqa: F811
    async with api.env.factory.session_factory() as s:
        version = (await s.execute(select(CustomerNode.version).where(CustomerNode.id == id_))).scalar_one()
    return await api.put(f"{T}/{id_}", params={"version": version}, json=body, headers=who(role))


async def test_a_renamed_channel_keeps_its_key_and_a_new_partner_s_orders_still_file_under_it(trees):
    online = await _id(trees, CustomerNode, match_key="online-d2c")
    r = await _put(trees, online, {"name": "Web shops", "code": "WEB"})
    assert r.status_code == 200 and r.json()["name"] == "Web shops"
    async with trees.env.factory.session_factory() as s:
        assert (await s.get(CustomerNode, online)).match_key == "online-d2c"  # unchanged: the filing finds it by it
    async with trees.env.factory(SYSTEM_ACTOR) as u:  # SHOP has no account node yet: it is made under the renamed channel
        u.session.add(Order(partner_code="SHOP", source_type="SHOPIFY", source_order_id="w1", fulfillment_status="Pending",
                            invoice_status="Pending", first_received_at=sa.func.now(), version=1,
                            ship_to={"city": "Toronto", "province_code": "ON", "country_code": "CA"}))
        await u.commit()
    async with trees.env.factory.session_factory() as s:
        node = await s.get(CustomerNode, (await s.execute(select(Order.customer_node_id).where(Order.source_order_id == "w1"))).scalar_one())
        assert node.path.startswith(f"/{online}/")


async def test_a_renamed_dc_keeps_its_gln_key(trees):
    await _orders(trees)
    dc = await _id(trees, CustomerNode, gln="1000000000001")
    assert (await _put(trees, dc, {"name": "Calgary DC (renamed)"})).status_code == 200
    async with trees.env.factory.session_factory() as s:
        n = await s.get(CustomerNode, dc)
        assert (n.match_key, n.gln, n.name) == ("1000000000001", "1000000000001", "Calgary DC (renamed)")


async def test_a_rename_onto_a_sibling_s_name_is_refused_and_onto_a_free_one_admitted(trees):
    account = await _account(trees, "LBL")
    a = (await _add(trees, account, "banner", "Alpha")).json()["id"]
    await _add(trees, account, "banner", "Beta")
    r = await _put(trees, a, {"name": " BETA "})
    assert r.status_code == 409 and r.json()["error"]["code"] == "tree.duplicate"
    assert "with this name already exists here" in r.json()["error"]["message"]
    assert "Beta" not in r.text  # nothing of the sibling: it may be one the person may not see
    assert (await _put(trees, a, {"name": "Gamma"})).status_code == 200
    assert (await _add(trees, account, "banner", "Alpha")).status_code == 409  # Alpha's key is still Gamma's: one node


async def test_a_province_needs_one_of_the_13_codes_which_then_never_changes(trees):
    acme = await _account(trees, "LBL")
    r = await _add(trees, acme, "province", "Ontario")
    assert r.status_code == 422 and r.json()["error"]["code"] == "tree.code_required" and "ON" in r.json()["error"]["details"]["allowed"]
    assert (await _add(trees, acme, "province", "Atlantis", "XX")).json()["error"]["code"] == "tree.code_unknown"
    r = await _add(trees, acme, "province", "Ontario", " on ")
    assert r.status_code == 201 and r.json()["code"] == "ON"
    prov = r.json()["id"]
    async with trees.env.factory.session_factory() as s:
        assert (await s.get(CustomerNode, prov)).match_key == "on"  # what the filing looks for
    r = await _put(trees, prov, {"code": "QC"})
    assert r.json()["error"]["code"] == "tree.code_fixed" and "Archive it" in r.json()["error"]["message"]
    assert (await _put(trees, prov, {"name": "Ontario (all)"})).status_code == 200  # the admission half: its name may change
    meta = (await trees.get(f"{T}/rules", headers=who("reader"))).json()
    assert "ON" in meta["coded"]["province"]


async def test_a_province_made_without_a_code_may_be_given_one_and_is_then_found_by_it(trees):
    acme = await _account(trees, "LBL")
    async with trees.env.factory(SYSTEM_ACTOR) as u:  # made before codes were required
        from app.platform.tree import add as tree_add
        old = await tree_add(u.session, CustomerNode(kind="province", name="Manitoba", match_key="manitoba"), acme)
        await u.commit()
    r = await _put(trees, old.id, {"code": "mb"})
    assert r.status_code == 200 and r.json()["code"] == "MB"
    async with trees.env.factory.session_factory() as s:
        assert (await s.get(CustomerNode, old.id)).match_key == "mb"
    assert (await _put(trees, old.id, {"code": "SK"})).json()["error"]["code"] == "tree.code_fixed"  # once given: fixed


async def test_a_move_onto_a_parent_that_already_has_that_key_is_409(trees):
    lbl, sob = await _account(trees, "LBL"), await _account(trees, "SOB")
    await _add(trees, lbl, "banner", "Acme")
    other = (await _add(trees, sob, "banner", "Acme")).json()["id"]
    r = await trees.post(f"{T}/{other}/move", json={"parent_id": lbl}, headers=who("cfg"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "tree.duplicate"
    wmt = await _account(trees, "WMT")
    assert (await trees.post(f"{T}/{other}/move", json={"parent_id": wmt}, headers=who("cfg"))).status_code == 200


async def test_a_code_longer_than_the_tree_keeps_is_422_and_a_code_is_cleared_with_an_empty_one(trees):
    ontario = await _id(trees, Place, kind="province", code="ON")
    r = await trees.post(P, json={"parent_id": ontario, "kind": "city", "name": "Long Code", "code": "X" * 11}, headers=who("cfg"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "tree.code_too_long" and r.json()["error"]["details"]["max"] == 10
    assert (await trees.post(P, json={"parent_id": ontario, "kind": "city", "name": "Short Code", "code": "X" * 10},
                             headers=who("cfg"))).status_code == 201
    acme = await _account(trees, "SOB")
    banner = (await _add(trees, acme, "banner", "Banner", "A-1")).json()["id"]
    assert (await _put(trees, banner, {"name": "Banner Co"})).json()["code"] == "A-1"  # left out: it stays
    assert (await _put(trees, banner, {"code": ""})).json()["code"] is None  # sent empty: cleared


async def test_a_name_of_spaces_only_is_refused(trees):
    account = await _account(trees, "LBL")
    assert (await _add(trees, account, "banner", "   ")).status_code == 422
    assert (await _add(trees, account, "banner", "  Spaced  ")).json()["name"] == "Spaced"


# The last review round (2026-12-01): lengths, other refusals, an account's channel, a location's place, the rename check.

async def test_a_gln_too_long_is_422_and_one_that_fits_is_admitted(trees):
    city = (await _add(trees, await _province(trees, await _account(trees, "WMT"), "AB"), "city", "Calgary")).json()["id"]
    r = await _add(trees, city, "location", None, ref="1" * 21)
    assert r.status_code == 422 and r.json()["error"]["code"] == "tree.ref_too_long" and r.json()["error"]["details"]["max"] == 20
    assert (await _add(trees, city, "location", None, ref="1" * 20)).status_code == 201


async def test_an_account_named_from_a_long_partner_name_is_cut_to_fit(trees):
    async with trees.env.factory.session_factory() as s:
        await s.execute(sa.update(Partner).where(Partner.code == "LBL").values(name="L" * 200))
        await s.commit()
    r = await _add(trees, await _id(trees, CustomerNode, match_key="retail-edi"), "account", None, ref="LBL")
    assert r.status_code == 201 and r.json()["name"] == "L" * 120


async def test_an_account_goes_under_its_partner_s_channel(trees):
    online = await _id(trees, CustomerNode, match_key="online-d2c")
    r = await _add(trees, online, "account", None, ref="LBL")  # a retail EDI partner under Online
    assert r.status_code == 422 and r.json()["error"]["code"] == "tree.wrong_channel"
    assert r.json()["error"]["details"]["channel"] == "retail-edi"
    assert (await _add(trees, await _id(trees, CustomerNode, match_key="retail-edi"), "account", None, ref="LBL")).status_code == 201


async def test_a_hand_added_location_is_placed_in_its_city(trees):
    city = (await _add(trees, await _province(trees, await _account(trees, "WMT"), "AB"), "city", "Red Deer")).json()["id"]
    dc = (await _add(trees, city, "location", "Red Deer DC", ref="3000000000001")).json()["id"]
    async with trees.env.factory.session_factory() as s:
        place = await s.get(Place, (await s.get(CustomerNode, dc)).place_id)
        province = await s.get(Place, place.parent_id)
    assert (place.kind, place.name, province.code) == ("city", "Red Deer", "AB")


async def test_a_name_like_a_sibling_s_partner_code_is_not_refused(trees):
    """The rename check compares names, not keys: an account may be called what another's key is (its partner code)."""
    await _account(trees, "LBL")
    sob = await _account(trees, "SOB")
    assert (await _put(trees, sob, {"name": "lbl"})).status_code == 200
    assert (await _put(trees, sob, {"name": "Loblaws"})).status_code == 409  # a sibling's name: refused


def test_a_refusal_of_the_database_other_than_a_duplicate_is_said_never_a_500():
    from sqlalchemy.exc import IntegrityError

    from app.platform.errors import BusinessError
    from app.platform.tree_api import TreeService
    fk = TreeService._duplicate(IntegrityError("UPDATE …", {}, Exception('violates foreign key constraint "fk_x"')), 1, "city")
    assert isinstance(fk, BusinessError) and fk.code == "tree.invalid" and fk.status_code == 422
    dup = TreeService._duplicate(IntegrityError("INSERT …", {}, Exception('violates unique constraint "uq_x_key"')), 1, "city")
    assert dup.code == "tree.duplicate" and dup.status_code == 409
