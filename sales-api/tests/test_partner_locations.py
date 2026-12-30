"""User 2026-12-10 (Federated Co-op's first PO): an 850 that names its places by code only, or leaves out the delivery date
or a price, waits in Review — and each of the three can be cleared: the address from the partner's locations at Re-check,
the date and the prices on the order. What an 850 does say always wins."""
import pytest
import sqlalchemy as sa

from app.domain.address import filled, missing_parts
from app.domain.sources import K
from app.models.config import DcRouting
from app.platform.actors import SYSTEM_ACTOR
from tests.test_orders import env, run_850, shopify_order  # noqa: F401 — a fixture
from tests.test_orders_api import CONFIG, OPERATOR, OPS, READER, api  # noqa: F401 — a fixture

PATH = "/api/v1/config/dc-routing"
CALGARY = {"partner_code": "LBL", "ship_to_gln": "2484054660000", "name": "CALGARY DC", "address1": "1 Test Rd", "city": "Calgary",
           "province": "AB", "zip": "t2p1a1"}
HEAD = {"partner_code": "LBL", "ship_to_gln": "2006946930000", "name": "HEAD OFFICE", "address1": "2 Test Ave", "city": "Saskatoon",
        "province": "SK", "zip": "S7K 1A1"}
OWN = {"ShipToAddress1": "9 Own St", "ShipToCity": "Toronto", "ShipToState": "ON", "ShipToZip": "M5H 1A1"}


def fcl(number="F-1", *, price=None, requested=None, part="L-555", **more):
    """A PO as TrueCommerce exported Federated Co-op's: the codes and names, no address, no date, no price."""
    line = {"Line": 1, "BuyerPart": part, "Quantity": 25, "UOM": "CA"} | ({"UnitPrice": price} if price else {})
    return {"PurchaseOrder": [{"TradingPartner": "LBL", "PurchaseOrderNumber": number, "PODate": "2026-12-10",
                               "ShipToCode": "2484054660000", "ShipToName": "FEDERATED CO-OP CALGARY",
                               "BillToCode": "2006946930000", "BillToName": "FEDERATED CO-OPERATIVES LTD",
                               "Lines": [line]} | ({"RequestedDeliveryDate": requested} if requested else {}) | more]}


async def status(api, number="F-1"):  # noqa: F811
    o, lines = await api.env.order(number)
    return o, lines


async def recheck(api, o):  # noqa: F811
    r = await api.post("/api/v1/orders/actions/recheck", json={"ids": {str(o.id): o.version}}, headers=OPERATOR)
    assert r.status_code == 200, r.text
    return r.json()


async def test_an_850_without_address_date_or_price_waits_in_review_and_each_can_be_cleared(api):  # noqa: F811
    # the sample uses the mapper's own names for them, or their absence would prove nothing
    assert set(OWN) | {"UnitPrice"} == {K[k] for k in ("ship_to_address1", "ship_to_city", "ship_to_state", "ship_to_zip", "unit_price")}
    await run_850(api.env, fcl())
    o, [line] = await status(api)
    assert o.fulfillment_status == "Review"
    assert "ship-to 2484054660000 has no address, city, province, postal code" in o.review_reason
    assert "no requested delivery date" in o.review_reason and "no price on the 850 for line 1" in o.review_reason

    # the two addresses, recorded once
    for a in (CALGARY, HEAD):
        r = await api.post(PATH, json=a, headers=CONFIG)
        assert r.status_code == 201, r.text
    assert (await api.get(f"{PATH}?search=CALGARY", headers=OPS)).json()["items"][0]["zip"] == "T2P 1A1"
    await recheck(api, o)
    o, _ = await status(api)
    assert o.fulfillment_status == "Review" and "ship-to" not in o.review_reason
    assert (o.ship_to["name"], o.ship_to["address1"], o.ship_to["zip"], o.ship_to["gln"]) == (
        "FEDERATED CO-OP CALGARY", "1 Test Rd", "T2P 1A1", "2484054660000")  # the 850's name stays
    assert (o.bill_to["address1"], o.bill_to["city"]) == ("2 Test Ave", "Saskatoon")

    # the date and the price, on the order
    body = {"reason": "the X12 file", "requested_delivery_date": "2026-12-24", "lines": [{"id": line.id, "unit_price": "185.94"}]}
    url = f"/api/v1/orders/{o.id}/po-details?version={o.version}"
    assert (await api.put(url, json=body, headers=READER)).status_code == 403
    r = await api.put(url, json=body, headers=OPERATOR)
    assert r.status_code == 200, r.text
    assert r.json()["fulfillment_status"] == "Pending" and r.json()["review_reason"] is None
    o, [line] = await status(api)
    assert str(o.requested_delivery_date) == "2026-12-24" and str(line.unit_price).rstrip("0") == "185.94"
    assert any("PO details filled in" in x["message"] for x in await api.env.q("SELECT message FROM sales_log"))
    assert (await api.put(url, json=body, headers=OPERATOR)).status_code == 409  # the page is stale

    # the same file again, still without them: nothing is lost, and the order does not fall back to Review
    await run_850(api.env, fcl() | {"Resent": True})
    o, [line] = await status(api)
    assert o.fulfillment_status == "Pending" and str(o.requested_delivery_date) == "2026-12-24" and line.unit_price is not None
    assert o.ship_to["address1"] == "1 Test Rd"

    # a corrected file: what it says wins
    await run_850(api.env, fcl(price="200.00", requested="2026-12-28", **OWN))
    o, [line] = await status(api)
    assert (o.fulfillment_status, str(o.requested_delivery_date), o.ship_to["address1"]) == ("Pending", "2026-12-28", "9 Own St")
    assert float(line.unit_price) == 200 and "address_source" not in o.ship_to


async def test_the_next_order_to_a_recorded_place_needs_nothing(api):  # noqa: F811
    assert (await api.post(PATH, json=CALGARY, headers=CONFIG)).status_code == 201
    await run_850(api.env, fcl("F-2", price="185.94", requested="2026-12-24"))
    o, _ = await status(api, "F-2")
    assert o.fulfillment_status == "Pending" and o.ship_to["city"] == "Calgary"
    assert o.bill_to["city"] == "Calgary" and o.bill_to["address_source"] == "ship_to"  # no bill-to recorded: the ship-to's


async def test_a_bill_to_that_lacks_only_a_part_stays_as_the_850_wrote_it(api):  # noqa: F811
    await run_850(api.env, fcl("F-8", price="1", requested="2026-12-24", BillToAddress1="3 Bill St", BillToCity="Regina", **OWN))
    o, _ = await status(api, "F-8")
    assert o.fulfillment_status == "Pending" and (o.bill_to["address1"], o.bill_to["city"]) == ("3 Bill St", "Regina")


async def test_a_corrected_address_is_taken_at_the_next_re_check_and_an_inactive_one_is_not_used(api):  # noqa: F811
    a = (await api.post(PATH, json=CALGARY, headers=CONFIG)).json()
    await run_850(api.env, fcl("F-3"))
    r = await api.put(f"{PATH}/{a['id']}?version={a['version']}", json={"address1": "5 New Rd"}, headers=CONFIG)
    assert r.status_code == 200, r.text
    o, _ = await status(api, "F-3")
    await recheck(api, o)
    assert (await status(api, "F-3"))[0].ship_to["address1"] == "5 New Rd"
    await api.post(f"{PATH}/{a['id']}/deactivate", headers=CONFIG)
    await run_850(api.env, fcl("F-4", price="1", requested="2026-12-24"))
    o, _ = await status(api, "F-4")
    assert o.fulfillment_status == "Review" and "has no address" in o.review_reason


async def test_another_partner_s_address_for_the_same_code_is_never_used(api):  # noqa: F811
    assert (await api.post(PATH, json=CALGARY | {"partner_code": "SOB"}, headers=CONFIG)).status_code == 201
    await run_850(api.env, fcl("F-5", price="1", requested="2026-12-24"))
    assert (await status(api, "F-5"))[0].fulfillment_status == "Review"


async def test_a_resent_line_for_another_product_does_not_keep_the_old_price(api):  # noqa: F811
    await run_850(api.env, fcl("F-6", price="185.94", requested="2026-12-24", **OWN))
    assert (await status(api, "F-6"))[0].fulfillment_status == "Pending"
    await run_850(api.env, fcl("F-6", part="OTHER", requested="2026-12-24", **OWN))
    o, [line] = await status(api, "F-6")
    assert line.unit_price is None and o.fulfillment_status == "Review"


async def test_po_details_are_refused_where_they_do_not_belong(api):  # noqa: F811
    await run_850(api.env, fcl("F-7", price="185.94", requested="2026-12-24", **OWN))
    o, [line] = await status(api, "F-7")
    put = f"/api/v1/orders/{o.id}/po-details"
    body = {"reason": "a mail", "lines": [{"id": line.id, "unit_price": "1"}]}
    r = await api.put(f"{put}?version={o.version}", json=body, headers=OPERATOR)  # the PO's own price stays
    assert r.json()["error"]["code"] == "order.po_price"
    assert (await api.put(f"{put}?version={o.version}", json={"reason": "x"}, headers=OPERATOR)).status_code == 422
    async with api.env.factory(SYSTEM_ACTOR) as u:
        await u.session.execute(sa.text("UPDATE sales_orders SET fulfillment_status = '940 Accepted' WHERE id = :i"), {"i": o.id})
        await u.commit()
    r = await api.put(f"{put}?version={o.version}", json={"reason": "a mail", "requested_delivery_date": "2026-12-25"}, headers=OPERATOR)
    assert r.json()["error"]["code"] == "order.po_details"
    api.env.shop.orders = [shopify_order(1, 9301)]
    await api.env.pull()
    s, _ = await api.env.order(1)
    r = await api.put(f"/api/v1/orders/{s.id}/po-details?version={s.version}", json={"reason": "a mail"}, headers=OPERATOR)
    assert r.json()["error"]["code"] == "order.po_details_source"


@pytest.mark.parametrize("change, field", [({"zip": "M5H 1A1"}, "zip"), ({"zip": "123"}, "zip"), ({"province": "ZZ"}, "province"),
                                           ({"address1": " "}, "address1"), ({"city": None}, "city")])
async def test_an_address_the_940_could_not_carry_is_refused(api, change, field):  # noqa: F811
    r = await api.post(PATH, json=CALGARY | change, headers=CONFIG)
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == field
    a = (await api.post(PATH, json=CALGARY, headers=CONFIG)).json()
    r = await api.put(f"{PATH}/{a['id']}?version={a['version']}", json=change, headers=CONFIG)  # one part of it alone, too
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == field
    assert (await api.post(PATH, json=CALGARY, headers=CONFIG)).json()["error"]["code"] == "dc_routing.taken"
    async with api.env.factory(SYSTEM_ACTOR) as u:
        assert (await u.session.execute(sa.select(sa.func.count()).select_from(DcRouting).where(DcRouting.partner_code == "LBL"))).scalar_one() == 1


async def test_a_location_holds_a_dc_an_address_or_both(api):  # noqa: F811
    only_dc = {"partner_code": "LBL", "ship_to_gln": "77", "dc_number": "6080"}
    r = await api.post(PATH, json={"partner_code": "LBL", "ship_to_gln": "78", "name": "X", "country": "CA"}, headers=CONFIG)
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == "dc_number"  # neither: it says nothing
    dc = (await api.post(PATH, json=only_dc | {"city": "", "country": "ca"}, headers=CONFIG)).json()
    assert (dc["dc_number"], dc["city"], dc["country"]) == ("6080", None, None)
    both = (await api.put(f"{PATH}/{dc['id']}?version={dc['version']}", json={k: CALGARY[k] for k in ("name", "address1", "city", "province", "zip")},
                          headers=CONFIG)).json()
    assert (both["dc_number"], both["zip"], both["country"]) == ("6080", "T2P 1A1", "CA")
    addr = (await api.put(f"{PATH}/{dc['id']}?version={both['version']}", json={"dc_number": ""}, headers=CONFIG)).json()
    assert addr["dc_number"] is None and addr["address1"] == "1 Test Rd"
    r = await api.put(f"{PATH}/{dc['id']}?version={addr['version']}", json={k: "" for k in ("address1", "city", "province", "zip")}, headers=CONFIG)
    assert r.status_code == 422  # the last thing it held


async def test_an_address_alone_is_not_a_dc_route(api):  # noqa: F811
    """FR-OB-03 stays: a partner that needs a DC number (Walmart) still waits for one."""
    assert (await api.post(PATH, json=CALGARY | {"partner_code": "WMT"}, headers=CONFIG)).status_code == 201
    po = fcl("W-1", price="1", requested="2026-12-24", part="W-1")
    po["PurchaseOrder"][0]["TradingPartner"] = "WMT"
    await run_850(api.env, po)
    o, _ = await status(api, "W-1")
    assert o.fulfillment_status == "Review" and "no DC number for ship-to 2484054660000" in o.review_reason
    assert o.ship_to["city"] == "Calgary" and "has no address" not in o.review_reason


def test_an_address_is_lent_as_one_block_never_half_of_each():
    half = {"gln": "1", "name": "DC", "address1": "7 Old Rd", "city": None, "province": "ON", "zip": None}
    known = {"name": "Book", "address1": "1 Test Rd", "address2": None, "city": "Calgary", "province": "AB", "zip": "T2P 1A1", "country": "CA"}
    out = filled(half, known, "partner_location")
    assert (out["name"], out["address1"], out["city"], out["province"]) == ("DC", "1 Test Rd", "Calgary", "AB") and not missing_parts(out)
    own = {"name": "DC", "address1": "7 Own Rd", "city": "Toronto", "province": "ON", "zip": "M5H 1A1"}
    assert filled(own, known, "partner_location") == own
    assert filled(own | {"name": None}, known, "partner_location")["name"] == "Book"
    assert filled(half, None, "partner_location") == half and filled(half, own | {"zip": ""}, "ship_to") == half


# ── Reopen order: a PO cancelled while it waited for its data ────────────────

async def press(api, action, o, reason=None, who=OPERATOR):  # noqa: F811
    r = await api.post(f"/api/v1/orders/actions/{action}", json={"ids": {str(o.id): o.version}} | ({"reason": reason} if reason else {}), headers=who)
    assert r.status_code == 200, r.text
    return r.json()


async def test_a_cancelled_po_is_reopened_into_review_and_goes_on_only_after_a_re_check(api):  # noqa: F811
    await run_850(api.env, fcl("R-1", price="1", requested="2026-12-24", **OWN))
    o, _ = await status(api, "R-1")
    async with api.env.factory(SYSTEM_ACTOR) as u:  # received before its partner had an abbreviation
        await u.session.execute(sa.text("UPDATE sales_orders SET source_reference = NULL WHERE id = :i"), {"i": o.id})
        await u.commit()
    await press(api, "cancel", o, "need update")
    await run_850(api.env, fcl("R-1", price="2", requested="2026-12-28", **OWN) | {"Resent": True})
    o, _ = await status(api, "R-1")
    assert o.fulfillment_status == "Cancelled"  # why Reopen is needed: a corrected file alone does not bring it back

    await press(api, "reopen", o, "the corrected PO came")
    o, _ = await status(api, "R-1")
    assert o.fulfillment_status == "Review" and o.review_reason.startswith("reopened: the corrected PO came")
    await press(api, "recheck", o)
    o, _ = await status(api, "R-1")
    assert (o.fulfillment_status, o.review_reason, o.source_reference) == ("Pending", None, "LBL-R-1")


async def test_reopen_takes_the_body_the_page_sends(api):  # noqa: F811
    """The dialog's form sends the reason both as the request's own and in `input` (RecordActionDialog)."""
    await run_850(api.env, fcl("R-3", price="1", requested="2026-12-24", **OWN))
    await press(api, "cancel", (await status(api, "R-3"))[0], "need update")
    o, _ = await status(api, "R-3")
    url, ids = "/api/v1/orders/actions/reopen", {str(o.id): o.version}
    r = await api.post(url, json={"ids": ids, "input": {"reason": "the first order"}}, headers=OPERATOR)
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == "reason"  # what the page sent before
    r = await api.post(url, json={"ids": ids, "reason": "the first order", "input": {"reason": "the first order"}}, headers=OPERATOR)
    assert r.status_code == 200 and (await status(api, "R-3"))[0].fulfillment_status == "Review"


async def test_what_is_not_reopened(api):  # noqa: F811
    await run_850(api.env, fcl("R-2", price="1", requested="2026-12-24", **OWN))
    o, _ = await status(api, "R-2")
    assert "not cancelled" in str(await press(api, "reopen", o, "a mistake"))
    await press(api, "cancel", o, "need update")
    o, _ = await status(api, "R-2")
    async with api.env.factory(SYSTEM_ACTOR) as u:  # a 940 was once made for it
        await u.session.execute(sa.text(
            "WITH d AS (INSERT INTO sales_documents (direction, origin, system, kind, remote_name, size, sha256, content, created_by_name) "
            "VALUES ('OUT', 'UNIOPS', 'RADIANT', '940_EDI', 'x.edi', 1, 'x', 'x', 't') RETURNING id) "
            "INSERT INTO sales_document_links (document_id, entity_type, entity_id) SELECT id, 'order', :i FROM d"), {"i": o.id})
        await u.commit()
    assert "a 940 was made for it" in str(await press(api, "reopen", o, "a mistake"))
    assert (await status(api, "R-2"))[0].fulfillment_status == "Cancelled"
