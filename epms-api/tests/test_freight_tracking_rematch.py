"""ISS-0297 point 3: a courier invoice line whose tracking numbers are changed
follows its new numbers.

PRD EPMS.md §3.21: FRT-006 (line 2606) — a shipment line matches the carrier's
pending shipment whose tracking number is any of the line's package numbers;
FRT-007 (line 2607) — tracking numbers can be changed on an unfinalised invoice;
FRT-008 (line 2608) — Finalise marks the matched shipments billed.

Before: the line kept the shipment of its old number (and that shipment's cost
center), Re-run auto-match did not change it, and Finalize billed the old
shipment while the shipment of the new number stayed pending. Now the line is
matched again by its new numbers with Auto-match's own rule.
"""
import pytest

from tests.test_freight import _no_outbound_calls, _register, world  # noqa: F401  (fixtures)
from tests.test_freight_one_line_per_shipment import _create, _ship, _shipment
from tests.test_freight_project import _register_project, rd  # noqa: F401  (fixture)

A = "1Z" + "E" * 14 + "11"   # registered, QA Lab
B = "1Z" + "F" * 14 + "12"   # registered, SC Selling
C = "1Z" + "G" * 14 + "13"   # registered, billed on another invoice
P = "1Z" + "H" * 14 + "14"   # registered project shipment
X = "1Z" + "J" * 14 + "15"   # never registered


async def _renumber(c, inv, line, number, **extra):
    return await c.patch(f"/api/v1/freight/invoices/{inv['id']}/lines/{line['id']}",
                         json={"tracking_no": number, "package_tracking_nos": [number], **extra})


def _line(resp, i=0):
    return resp.json()["lines"][i]


async def test_a_line_changed_to_another_registered_number_follows_that_shipment(admin_client, world):
    a = (await _register(admin_client, world, A, "qa_lab")).json()
    b = (await _register(admin_client, world, B, "sc_sell")).json()
    inv = await _create(admin_client, world, "TR-1", [_ship(A, "10.00")], "10.00")
    assert (inv["lines"][0]["shipment_id"], inv["lines"][0]["cost_center_id"]) == (a["id"], str(world["qa_lab"]))

    r = await _renumber(admin_client, inv, inv["lines"][0], B)
    assert r.status_code == 200, r.text
    ln = _line(r)
    assert (ln["tracking_no"], ln["shipment_id"], ln["cost_center_id"], ln["match_status"]) == \
        (B, b["id"], str(world["sc_sell"]), "auto")
    # Re-run auto-match gives the same answer.
    again = await admin_client.post(f"/api/v1/freight/invoices/{inv['id']}/auto-match")
    assert (_line(again)["shipment_id"], _line(again)["cost_center_id"]) == (b["id"], str(world["sc_sell"]))
    # Finalize bills the shipment of the new number; the old one stays pending.
    assert (await admin_client.post(f"/api/v1/freight/invoices/{inv['id']}/finalize")).status_code == 200
    assert (await _shipment(admin_client, world, B))["status"] == "billed"
    assert (await _shipment(admin_client, world, A))["status"] == "pending"


async def test_a_corrected_typo_takes_the_registered_shipment_and_its_cost_center(admin_client, world):
    a = (await _register(admin_client, world, A, "qa_lab")).json()
    inv = await _create(admin_client, world, "TR-2", [_ship(X, "10.00")], "10.00")
    assert (inv["lines"][0]["match_status"], inv["lines"][0]["cost_center_id"]) == ("unregistered", None)
    ln = _line(await _renumber(admin_client, inv, inv["lines"][0], A))
    assert (ln["shipment_id"], ln["cost_center_id"], ln["match_status"]) == (a["id"], str(world["qa_lab"]), "auto")


async def test_a_number_that_matches_nothing_leaves_the_line_not_registered(admin_client, world):
    await _register(admin_client, world, A, "qa_lab")
    inv = await _create(admin_client, world, "TR-3", [
        _ship(A, "10.00"),
        {"charge_type": "pickup", "ship_date": "2026-10-06", "amount": "4.00", "tax_amount": "0"},
    ], "14.00")
    ship, pick = inv["lines"]
    assert (pick["linked_line_id"], pick["cost_center_id"]) == (ship["id"], str(world["qa_lab"]))
    r = await _renumber(admin_client, inv, ship, X)
    ln, pk = _line(r, 0), _line(r, 1)
    assert (ln["shipment_id"], ln["cost_center_id"], ln["match_status"]) == (None, None, "unregistered")
    # The pickup that follows it keeps its cost center until one is chosen for the line…
    assert pk["cost_center_id"] == str(world["qa_lab"])
    assert any("no cost center" in b for b in r.json()["finalize_blockers"])
    # …and moves with the line once it is chosen.
    r = await admin_client.patch(f"/api/v1/freight/invoices/{inv['id']}/lines/{ship['id']}",
                                 json={"cost_center_id": str(world["sc_sell"])})
    assert (_line(r, 0)["match_status"], _line(r, 1)["cost_center_id"]) == ("manual", str(world["sc_sell"]))
    # Finalize records the new number as a shipment from the invoice.
    assert (await admin_client.post(f"/api/v1/freight/invoices/{inv['id']}/finalize")).status_code == 200
    s = await _shipment(admin_client, world, X)
    assert (s["source"], s["status"]) == ("from_invoice", "billed")
    assert (await _shipment(admin_client, world, A))["status"] == "pending"


async def test_a_pickup_follows_its_line_to_the_new_cost_center(admin_client, world):
    await _register(admin_client, world, A, "qa_lab")
    await _register(admin_client, world, B, "sc_sell")
    inv = await _create(admin_client, world, "TR-4", [
        _ship(A, "10.00"),
        {"charge_type": "pickup", "ship_date": "2026-10-06", "amount": "4.00", "tax_amount": "0"},
    ], "14.00")
    r = await _renumber(admin_client, inv, inv["lines"][0], B)
    assert (_line(r, 0)["cost_center_id"], _line(r, 1)["cost_center_id"]) == (str(world["sc_sell"]),) * 2


async def test_a_number_billed_on_another_invoice_is_flagged_billed_before(admin_client, world):
    await _register(admin_client, world, C, "qa_lab")
    first = await _create(admin_client, world, "TR-5A", [_ship(C, "10.00")], "10.00")
    assert (await admin_client.post(f"/api/v1/freight/invoices/{first['id']}/finalize")).status_code == 200
    inv = await _create(admin_client, world, "TR-5B", [_ship(X, "3.00")], "3.00")
    r = await _renumber(admin_client, inv, inv["lines"][0], C)
    ln = _line(r)
    assert ln["match_status"] == "duplicate_billing"
    assert ln["previously_billed_on"].startswith("TR-5A")
    assert any("already billed" in b for b in r.json()["finalize_blockers"])


async def test_an_adjustment_follows_its_shipment_wherever_it_was_billed(admin_client, world):
    c = (await _register(admin_client, world, C, "qa_lab")).json()
    first = await _create(admin_client, world, "TR-6A", [_ship(C, "10.00")], "10.00")
    assert (await admin_client.post(f"/api/v1/freight/invoices/{first['id']}/finalize")).status_code == 200
    inv = await _create(admin_client, world, "TR-6B", [_ship(X, "2.00", kind="adjustment")], "2.00")
    ln = _line(await _renumber(admin_client, inv, inv["lines"][0], C))
    assert (ln["shipment_id"], ln["cost_center_id"], ln["match_status"]) == (c["id"], str(world["qa_lab"]), "auto")


async def test_a_project_shipment_is_prefilled_and_waits_for_confirmation(admin_client, world, rd):  # noqa: F811
    await _register_project(admin_client, world, tracking=P)
    inv = await _create(admin_client, world, "TR-7", [_ship(X, "10.00")], "10.00")
    r = await _renumber(admin_client, inv, inv["lines"][0], P)
    ln = _line(r)
    assert (ln["match_status"], ln["cost_center_id"]) == ("project", str(rd))
    assert any("project-related" in b for b in r.json()["finalize_blockers"])


async def test_a_shipment_another_line_has_is_refused_and_nothing_changes(admin_client, world):
    a = (await _register(admin_client, world, A, "qa_lab")).json()
    inv = await _create(admin_client, world, "TR-8", [_ship(A, "10.00"), _ship(X, "5.00")], "15.00")
    second = inv["lines"][1]
    r = await _renumber(admin_client, inv, second, A)
    assert r.status_code == 422
    assert "already matched to line #1" in r.json()["detail"]
    after = (await admin_client.get(f"/api/v1/freight/invoices/{inv['id']}")).json()["lines"]
    assert (after[0]["shipment_id"], after[1]["tracking_no"], after[1]["shipment_id"]) == (a["id"], X, None)


async def test_a_cost_center_sent_with_the_new_number_is_kept(admin_client, world):
    b = (await _register(admin_client, world, B, "sc_sell")).json()
    inv = await _create(admin_client, world, "TR-9", [_ship(X, "10.00")], "10.00")
    ln = _line(await _renumber(admin_client, inv, inv["lines"][0], B, cost_center_id=str(world["qa_lab"])))
    assert (ln["shipment_id"], ln["cost_center_id"], ln["match_status"]) == (b["id"], str(world["qa_lab"]), "manual")


async def test_unchanged_numbers_and_other_edits_keep_the_line_as_it_was(admin_client, world):
    a = (await _register(admin_client, world, A, "qa_lab")).json()
    b = (await _register(admin_client, world, B, "sc_sell")).json()
    inv = await _create(admin_client, world, "TR-10", [_ship(X, "10.00")], "10.00")
    url = f"/api/v1/freight/invoices/{inv['id']}/lines/{inv['lines'][0]['id']}"
    # Linked by hand to a shipment registered under another number (FRT-007).
    r = await admin_client.patch(url, json={"shipment_id": a["id"]})
    assert (_line(r)["shipment_id"], _line(r)["match_status"]) == (a["id"], "manual")
    # Same numbers sent again (other spelling): nothing is re-matched.
    r = await admin_client.patch(url, json={"tracking_no": X.lower(), "package_tracking_nos": [X]})
    assert (_line(r)["shipment_id"], _line(r)["match_status"]) == (a["id"], "manual")
    # Amount only: unchanged as before.
    r = await admin_client.patch(url, json={"amount": "10.00"})
    assert (_line(r)["shipment_id"], _line(r)["cost_center_id"]) == (a["id"], str(world["qa_lab"]))
    # A hand link sent together with new numbers wins over the re-match.
    r = await admin_client.patch(url, json={"tracking_no": B, "package_tracking_nos": [B], "shipment_id": a["id"]})
    assert (_line(r)["shipment_id"], _line(r)["match_status"]) == (a["id"], "manual")
    assert b["id"] != a["id"]


async def test_a_pickup_line_number_edit_is_unchanged(admin_client, world):
    await _register(admin_client, world, A, "qa_lab")
    inv = await _create(admin_client, world, "TR-11", [
        _ship(A, "10.00"),
        {"charge_type": "pickup", "ship_date": "2026-10-06", "amount": "4.00", "tax_amount": "0"},
    ], "14.00")
    pick = inv["lines"][1]
    r = await admin_client.patch(f"/api/v1/freight/invoices/{inv['id']}/lines/{pick['id']}",
                                 json={"tracking_no": X, "package_tracking_nos": [X]})
    pk = _line(r, 1)
    assert (pk["match_status"], pk["linked_line_id"], pk["cost_center_id"]) == \
        ("manual", inv["lines"][0]["id"], str(world["qa_lab"]))
