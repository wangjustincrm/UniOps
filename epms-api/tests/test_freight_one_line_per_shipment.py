"""ISS-0294: one shipment, one shipment line of a courier invoice.

PRD EPMS.md §3.21 FRT-004 / FRT-006 / FRT-007 / FRT-008; design note
docs/superpowers/specs/2026-10-19-freight-payment-design.md §6.2 ("一张运单只能对上一行").
Adjustments and pickups may still follow a shipment that a shipment line has.
"""
from decimal import Decimal

import pytest

from tests.test_freight import _no_outbound_calls, _register, world  # noqa: F401  (fixtures)

A = "1Z" + "A" * 14 + "01"
B = "1Z" + "B" * 14 + "02"
X = "1Z" + "C" * 14 + "03"   # never registered
Y = "1Z" + "D" * 14 + "04"   # never registered


def _inv(w, number, lines, amount, tax="0", dates=("2026-10-10", "2026-10-26"), currency="CAD"):
    return {"carrier_id": w["carrier"], "vendor_invoice_number": number,
            "invoice_date": dates[0], "due_date": dates[1], "currency": currency,
            "amount": amount, "tax_amount": tax, "lines": lines}


def _ship(trk, amt, kind="shipment"):
    return {"charge_type": kind, "tracking_no": trk, "ship_date": "2026-10-06",
            "amount": amt, "tax_amount": "0"}


async def _create(c, w, number, lines, amount, **kw):
    r = await c.post("/api/v1/freight/invoices", json=_inv(w, number, lines, amount, **kw))
    assert r.status_code == 201, r.text
    return r.json()


async def _shipment(c, w, trk):
    return (await c.get("/api/v1/freight/shipments", params={"search": trk, "carrier_id": w["carrier"]})).json()["items"][0]


async def _patch(c, inv, line, body):
    return await c.patch(f"/api/v1/freight/invoices/{inv['id']}/lines/{line['id']}", json=body)


# 1 + 3: a shipment line cannot take the shipment another shipment line has,
# so Auto-match can no longer take it away from the correct line.
async def test_shipment_line_cannot_take_another_shipment_lines_shipment(admin_client, world):
    c, w = admin_client, world
    await _register(c, w, A, "qa_lab")
    await _register(c, w, B, "sc_sell")
    inv = await _create(c, w, "ONE-1", [_ship(A, "10.00"), _ship(X, "20.00")], "30.00")
    l1, l2 = inv["lines"]
    assert (l1["match_status"], l2["match_status"]) == ("auto", "unregistered")
    sa, sb = await _shipment(c, w, A), await _shipment(c, w, B)

    r = await _patch(c, inv, l2, {"shipment_id": sa["id"]})
    assert r.status_code == 422, r.text
    assert A in r.json()["detail"] and "line #1" in r.json()["detail"]

    # The refusal changed nothing; Auto-match keeps A on line 1.
    r = await c.post(f"/api/v1/freight/invoices/{inv['id']}/auto-match")
    l1, l2 = r.json()["lines"]
    assert (l1["shipment_id"], l1["match_status"], l1["cost_center_id"]) == \
        (sa["id"], "auto", str(w["qa_lab"]))
    assert l2["shipment_id"] is None

    # The normal case still works: line 2 registered under another number (B).
    r = await _patch(c, inv, l2, {"shipment_id": sb["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["lines"][1]["cost_center_id"] == str(w["sc_sell"])


async def test_shipment_line_cannot_be_linked_to_a_billed_shipment(admin_client, world):
    c, w = admin_client, world
    await _register(c, w, A, "qa_lab")
    first = await _create(c, w, "ONE-2A", [_ship(A, "10.00")], "10.00")
    assert (await c.post(f"/api/v1/freight/invoices/{first['id']}/finalize")).status_code == 200
    sa = await _shipment(c, w, A)
    assert sa["status"] == "billed"

    inv = await _create(c, w, "ONE-2B", [_ship(X, "5.00"), _ship(Y, "2.00", "adjustment")], "7.00")
    ship_line, adj_line = inv["lines"]
    r = await _patch(c, inv, ship_line, {"shipment_id": sa["id"]})
    assert r.status_code == 422, r.text
    assert "already billed on ONE-2A (CA$10.00)" in r.json()["detail"]
    # An adjustment follows its shipment wherever it was billed (FRT-006).
    r = await _patch(c, inv, adj_line, {"shipment_id": sa["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["lines"][1]["cost_center_id"] == str(w["qa_lab"])
    # ONE-2B is not finalised yet: its adjustment is not billed on A yet.
    sa = await _shipment(c, w, A)
    assert Decimal(sa["billed_amount"]) == Decimal("10.00")
    assert [i["invoice_number"] for i in sa["billed_invoices"]] == ["ONE-2A"]


async def test_hand_set_adjustment_does_not_take_the_shipment_from_its_line(admin_client, world):
    c, w = admin_client, world
    await _register(c, w, A, "qa_lab")
    inv = await _create(c, w, "ONE-3", [_ship(A, "10.00"), _ship(A, "3.00", "adjustment")], "13.00")
    sa = await _shipment(c, w, A)
    l1, adj = inv["lines"]
    r = await _patch(c, inv, adj, {"shipment_id": sa["id"]})        # FRT-007: set by hand
    assert r.status_code == 200, r.text
    r = await c.post(f"/api/v1/freight/invoices/{inv['id']}/auto-match")
    l1, adj = r.json()["lines"]
    assert (l1["shipment_id"], l1["match_status"], l1["cost_center_id"]) == \
        (sa["id"], "auto", str(w["qa_lab"]))
    assert (adj["shipment_id"], adj["match_status"]) == (sa["id"], "manual")


# 2: Finalize does not put a second shipment line on one shipment.
async def test_same_tracking_on_two_shipment_lines_blocks_finalize(admin_client, world):
    c, w = admin_client, world
    await _register(c, w, A, "qa_lab")
    await _register(c, w, B, "sc_sell")
    inv = await _create(c, w, "ONE-4", [_ship(A, "10.00"), _ship(A, "4.00")], "14.00")
    l1, l2 = inv["lines"]
    assert (l1["match_status"], l2["match_status"]) == ("auto", "unregistered")
    r = await _patch(c, inv, l2, {"cost_center_id": str(w["sc_sell"])})
    blockers = r.json()["finalize_blockers"]
    assert any(A in b and "#1, #2" in b for b in blockers), blockers
    fin = await c.post(f"/api/v1/freight/invoices/{inv['id']}/finalize")
    assert fin.status_code == 422 and A in fin.json()["detail"]
    assert (await _shipment(c, w, A))["status"] == "pending"

    # Corrected by linking the extra line to the shipment it really is.
    sb = await _shipment(c, w, B)
    r = await _patch(c, inv, l2, {"shipment_id": sb["id"]})
    assert r.status_code == 200 and r.json()["finalize_blockers"] == [], r.text
    assert (await c.post(f"/api/v1/freight/invoices/{inv['id']}/finalize")).status_code == 200


async def test_same_unregistered_number_on_two_shipment_lines_blocks_finalize(admin_client, world):
    c, w = admin_client, world
    inv = await _create(c, w, "ONE-5", [_ship(Y, "6.00"), _ship(Y, "1.00")], "7.00")
    for ln in inv["lines"]:
        r = await _patch(c, inv, ln, {"cost_center_id": str(w["sc_sell"])})
    blockers = r.json()["finalize_blockers"]
    assert any(Y in b and "#1, #2" in b for b in blockers), blockers
    assert (await c.post(f"/api/v1/freight/invoices/{inv['id']}/finalize")).status_code == 422
    items = (await c.get("/api/v1/freight/shipments", params={"search": Y, "carrier_id": w["carrier"]})).json()["items"]
    assert items == []


# 4 + 5: an adjustment for a shipment on the same invoice follows it, and the
# shipment's billed amount is the sum of its lines on every finalised invoice.
async def test_adjustment_follows_a_shipment_on_the_same_invoice(admin_client, world):
    c, w = admin_client, world
    await _register(c, w, A, "qa_lab")
    inv = await _create(c, w, "ONE-6", [_ship(A, "10.00"), _ship(A, "3.00", "adjustment")], "13.00")
    sa = await _shipment(c, w, A)
    l1, adj = inv["lines"]
    assert (l1["shipment_id"], l1["match_status"]) == (sa["id"], "auto")
    assert (adj["shipment_id"], adj["match_status"], adj["cost_center_id"]) == \
        (sa["id"], "auto", str(w["qa_lab"]))
    assert inv["finalize_blockers"] == []

    assert (await c.post(f"/api/v1/freight/invoices/{inv['id']}/finalize")).status_code == 200
    listed = await _shipment(c, w, A)
    assert (listed["status"], listed["invoice_number"]) == ("billed", "ONE-6")
    assert Decimal(listed["billed_amount"]) == Decimal("13.00")
    # One invoice (the common case): the list holds just that one.
    assert listed["billed_invoices"] == [{"id": inv["id"], "invoice_number": "ONE-6"}]
    assert listed["invoice_id"] == inv["id"]
    detail = (await c.get(f"/api/v1/freight/shipments/{sa['id']}")).json()
    assert Decimal(detail["billed_amount"]) == Decimal("13.00")
    assert detail["billed_invoices"] == [{"id": inv["id"], "invoice_number": "ONE-6"}]


async def test_adjustment_printed_before_its_shipment_line(admin_client, world):
    c, w = admin_client, world
    await _register(c, w, A, "qa_lab")
    inv = await _create(c, w, "ONE-7", [_ship(A, "-2.00", "adjustment"), _ship(A, "10.00")], "8.00")
    sa = await _shipment(c, w, A)
    adj, l2 = inv["lines"]
    assert (l2["shipment_id"], l2["match_status"]) == (sa["id"], "auto")
    assert (adj["shipment_id"], adj["match_status"]) == (sa["id"], "auto")
    assert inv["finalize_blockers"] == []


async def test_billed_amount_is_the_sum_of_the_invoices_lines(admin_client, world):
    # The adjustment linked by hand (works before and after the fix): the
    # shipment list showed only one line's amount (3.00 instead of 13.00).
    c, w = admin_client, world
    await _register(c, w, A, "qa_lab")
    inv = await _create(c, w, "ONE-8", [_ship(A, "10.00"), _ship(B, "3.00", "adjustment")], "13.00")
    sa = await _shipment(c, w, A)
    r = await _patch(c, inv, inv["lines"][1], {"shipment_id": sa["id"]})
    assert r.status_code == 200 and r.json()["finalize_blockers"] == [], r.text
    assert (await c.post(f"/api/v1/freight/invoices/{inv['id']}/finalize")).status_code == 200
    for s in ((await _shipment(c, w, A)),
              (await c.get(f"/api/v1/freight/shipments/{sa['id']}")).json()):
        assert (s["status"], s["invoice_number"]) == ("billed", "ONE-8")
        assert Decimal(s["billed_amount"]) == Decimal("13.00")
        assert [i["invoice_number"] for i in s["billed_invoices"]] == ["ONE-8"]


async def test_billed_amount_totals_every_finalised_invoice(admin_client, world):
    # Decision 27/11 (ISS-0294): a billed shipment shows the total of all its
    # lines on ALL finalised invoices, and all those invoice numbers. Before,
    # a later invoice with only an adjustment of 2.00 showed 2.00, not 15.00.
    c, w = admin_client, world
    await _register(c, w, A, "qa_lab")
    x = await _create(c, w, "ONE-9X", [_ship(A, "10.00"), _ship(A, "3.00", "adjustment")], "13.00")
    assert (await c.post(f"/api/v1/freight/invoices/{x['id']}/finalize")).status_code == 200
    sa = await _shipment(c, w, A)
    y = await _create(c, w, "ONE-9Y", [_ship(A, "2.00", "adjustment")], "2.00",
                      dates=("2026-10-24", "2026-11-09"))
    assert (y["lines"][0]["shipment_id"], y["lines"][0]["match_status"]) == (sa["id"], "auto")

    # Y not finalised yet (unmatched): not counted.
    before_y = await _shipment(c, w, A)
    assert Decimal(before_y["billed_amount"]) == Decimal("13.00")
    assert before_y["invoice_number"] == "ONE-9X"

    assert (await c.post(f"/api/v1/freight/invoices/{y['id']}/finalize")).status_code == 200
    after_y = [(await _shipment(c, w, A)),
               (await c.get(f"/api/v1/freight/shipments/{sa['id']}")).json()]
    for s in after_y:
        assert s["status"] == "billed"
        assert Decimal(s["billed_amount"]) == Decimal("15.00")   # was 2.00 (Y's line only)
        assert (s["invoice_id"], s["invoice_number"]) == (y["id"], "ONE-9Y")   # latest
    both = [{"id": x["id"], "invoice_number": "ONE-9X"}, {"id": y["id"], "invoice_number": "ONE-9Y"}]
    for s in after_y:
        assert s["billed_invoices"] == both                     # oldest invoice date first
    assert before_y["billed_invoices"] == [{"id": x["id"], "invoice_number": "ONE-9X"}]

    # Reopened (back to unmatched): Y drops out again.
    assert (await c.post(f"/api/v1/freight/invoices/{y['id']}/reopen")).status_code == 200
    s = await _shipment(c, w, A)
    assert Decimal(s["billed_amount"]) == Decimal("13.00")
    assert [i["invoice_number"] for i in s["billed_invoices"]] == ["ONE-9X"]


# 7 (comment 27/11): the "Billed before" hint on a later invoice names every
# earlier finalised invoice that billed the shipment and the total billed
# there (all lines, before tax) - the same rule as the shipment's billed
# amount above. Before, it showed one line's amount (3.00 or 10.00, by
# whichever row came last) instead of 13.00.
async def _hint(c, inv):
    line = (await c.get(f"/api/v1/freight/invoices/{inv['id']}")).json()["lines"][0]
    assert line["match_status"] == "duplicate_billing", line
    return line["previously_billed_on"]


@pytest.mark.parametrize("adj_first", [False, True])
async def test_billed_before_hint_totals_the_earlier_invoice(admin_client, world, adj_first):
    c, w = admin_client, world
    await _register(c, w, A, "qa_lab")
    tag = "B" if adj_first else "A"
    x_lines = [_ship(A, "10.00"), _ship(A, "3.00", "adjustment")]
    if adj_first:
        x_lines.reverse()
    x = await _create(c, w, f"ONE-10X{tag}", x_lines, "13.00")
    assert x["finalize_blockers"] == []
    assert (await c.post(f"/api/v1/freight/invoices/{x['id']}/finalize")).status_code == 200
    y = await _create(c, w, f"ONE-10Y{tag}", [_ship(A, "5.00")], "5.00",
                      dates=("2026-11-10", "2026-11-26"))
    assert await _hint(c, y) == f"ONE-10X{tag} (CA$13.00)"


async def test_billed_before_hint_names_every_earlier_invoice(admin_client, world):
    c, w = admin_client, world
    await _register(c, w, A, "qa_lab")
    x = await _create(c, w, "ONE-11X", [_ship(A, "10.00"), _ship(A, "3.00", "adjustment")], "13.00")
    assert (await c.post(f"/api/v1/freight/invoices/{x['id']}/finalize")).status_code == 200
    z = await _create(c, w, "ONE-11Z", [_ship(A, "2.00", "adjustment")], "2.00",
                      dates=("2026-10-24", "2026-11-09"))
    assert (await c.post(f"/api/v1/freight/invoices/{z['id']}/finalize")).status_code == 200
    y = await _create(c, w, "ONE-11Y", [_ship(A, "5.00")], "5.00",
                      dates=("2026-11-10", "2026-11-26"))
    assert await _hint(c, y) == "ONE-11X, ONE-11Z (CA$15.00)"      # oldest invoice date first
    # Same total as the shipment list / detail shows for that shipment.
    assert Decimal((await _shipment(c, w, A))["billed_amount"]) == Decimal("15.00")


async def test_billed_before_hint_skips_an_unfinalised_invoice(admin_client, world):
    c, w = admin_client, world
    await _register(c, w, A, "qa_lab")
    x = await _create(c, w, "ONE-12X", [_ship(A, "10.00")], "10.00")
    assert (await c.post(f"/api/v1/freight/invoices/{x['id']}/finalize")).status_code == 200
    z = await _create(c, w, "ONE-12Z", [_ship(A, "2.00", "adjustment")], "2.00",
                      dates=("2026-10-24", "2026-11-09"))
    y = await _create(c, w, "ONE-12Y", [_ship(A, "5.00")], "5.00",
                      dates=("2026-11-10", "2026-11-26"))
    assert await _hint(c, y) == "ONE-12X (CA$10.00)"               # Z not finalised yet
    assert (await c.post(f"/api/v1/freight/invoices/{z['id']}/finalize")).status_code == 200
    assert await _hint(c, y) == "ONE-12X, ONE-12Z (CA$12.00)"
    assert (await c.post(f"/api/v1/freight/invoices/{z['id']}/reopen")).status_code == 200
    assert await _hint(c, y) == "ONE-12X (CA$10.00)"               # reopened: out again


# The refusal for linking a shipment line by hand to an already billed
# shipment uses the same rule and text as the "Billed before" hint: every
# earlier finalised invoice and the total there, in the invoices' currency
# (as the pages show amounts: CA$ for CAD, US$ for USD — ISS-0307).
async def test_billed_shipment_refusal_names_every_invoice_and_total(admin_client, world):
    c, w = admin_client, world
    await _register(c, w, A, "qa_lab")
    x = await _create(c, w, "ONE-13X", [_ship(A, "10.00"), _ship(A, "3.00", "adjustment")], "13.00")
    assert (await c.post(f"/api/v1/freight/invoices/{x['id']}/finalize")).status_code == 200
    z = await _create(c, w, "ONE-13Z", [_ship(A, "2.00", "adjustment")], "2.00",
                      dates=("2026-10-24", "2026-11-09"))
    assert (await c.post(f"/api/v1/freight/invoices/{z['id']}/finalize")).status_code == 200
    sa = await _shipment(c, w, A)
    inv = await _create(c, w, "ONE-13Y", [_ship(X, "5.00")], "5.00", dates=("2026-11-10", "2026-11-26"))
    r = await _patch(c, inv, inv["lines"][0], {"shipment_id": sa["id"]})
    assert r.status_code == 422, r.text
    assert "already billed on ONE-13X, ONE-13Z (CA$15.00)" in r.json()["detail"]


async def test_billed_before_hint_shows_the_invoice_currency(admin_client, world):
    c, w = admin_client, world
    await _register(c, w, A, "qa_lab")
    x = await _create(c, w, "ONE-14X", [_ship(A, "10.00")], "10.00", currency="USD")
    assert (await c.post(f"/api/v1/freight/invoices/{x['id']}/finalize")).status_code == 200
    y = await _create(c, w, "ONE-14Y", [_ship(A, "5.00")], "5.00",
                      dates=("2026-11-10", "2026-11-26"), currency="USD")
    assert await _hint(c, y) == "ONE-14X (US$10.00)"


# Decided 27/11: a pickup (or fee) line is not a charge for the parcel itself
# (one pickup may collect several parcels), so it never counts in the
# shipment's billed total or the "Billed before" hint, even when someone
# linked it to the shipment by hand.
async def test_pickup_linked_by_hand_is_not_in_the_billed_total(admin_client, world):
    c, w = admin_client, world
    await _register(c, w, A, "qa_lab")
    x = await _create(c, w, "ONE-15X", [_ship(A, "10.00"), _ship(None, "4.00", "pickup")], "14.00")
    sa = await _shipment(c, w, A)
    r = await _patch(c, x, x["lines"][1], {"shipment_id": sa["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["lines"][1]["shipment_id"] == sa["id"]
    r = await c.post(f"/api/v1/freight/invoices/{x['id']}/finalize")
    assert r.status_code == 200, r.text
    s = await _shipment(c, w, A)
    assert Decimal(s["billed_amount"]) == Decimal("10.00")
    y = await _create(c, w, "ONE-15Y", [_ship(A, "5.00")], "5.00", dates=("2026-11-10", "2026-11-26"))
    assert await _hint(c, y) == "ONE-15X (CA$10.00)"
