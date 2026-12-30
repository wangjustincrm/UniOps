"""ISS-0420 A6: a change to a freight invoice line marks it set by hand
(FRT-007) without hiding what the matcher found.

PRD EPMS.md §3.21:
- FRT-007 "each line's cost center, amount, tax, tracking numbers and the
  shipment a pickup follows can be changed; a change marks the line as set by
  hand."
- FRT-006 "Auto-match ... never changes a line set by hand"; "A shipment already
  billed on another invoice is flagged Billed before and needs a decision."

Before: changing only the tracking numbers left the line unmarked, and changing
only the amount or tax of a Billed before line turned it "manual", which also
cleared the Billed before blocker without anyone deciding it.
"""
from tests.test_freight import _no_outbound_calls, _register, world  # noqa: F401  (fixtures)
from tests.test_freight_one_line_per_shipment import _create, _ship
from tests.test_freight_tracking_rematch import A, B, C, X, _line, _renumber


async def _patch(c, inv, line, **body):
    return await c.patch(f"/api/v1/freight/invoices/{inv['id']}/lines/{line['id']}", json=body)


async def test_new_tracking_numbers_mark_the_line_and_keep_the_match(admin_client, world):
    b = (await _register(admin_client, world, B, "sc_sell")).json()
    await _register(admin_client, world, A, "qa_lab")
    inv = await _create(admin_client, world, "SBH-1", [_ship(A, "10.00")], "10.00")
    assert inv["lines"][0]["set_by_hand"] is False
    ln = _line(await _renumber(admin_client, inv, inv["lines"][0], B))
    assert (ln["shipment_id"], ln["match_status"], ln["set_by_hand"]) == (b["id"], "auto", True)


async def test_new_numbers_billed_before_stay_billed_before_and_marked(admin_client, world):
    await _register(admin_client, world, C, "qa_lab")
    first = await _create(admin_client, world, "SBH-2A", [_ship(C, "10.00")], "10.00")
    assert (await admin_client.post(f"/api/v1/freight/invoices/{first['id']}/finalize")).status_code == 200
    inv = await _create(admin_client, world, "SBH-2B", [_ship(X, "3.00")], "3.00")
    r = await _renumber(admin_client, inv, inv["lines"][0], C)
    ln = _line(r)
    assert (ln["match_status"], ln["set_by_hand"]) == ("duplicate_billing", True)
    assert any("already billed" in b for b in r.json()["finalize_blockers"])


async def test_a_new_amount_on_a_billed_before_line_does_not_decide_it(admin_client, world):
    await _register(admin_client, world, C, "qa_lab")
    first = await _create(admin_client, world, "SBH-3A", [_ship(C, "10.00")], "10.00")
    assert (await admin_client.post(f"/api/v1/freight/invoices/{first['id']}/finalize")).status_code == 200
    inv = await _create(admin_client, world, "SBH-3B", [_ship(C, "10.00")], "12.00")
    assert inv["lines"][0]["match_status"] == "duplicate_billing"
    for body in ({"amount": "12.00"}, {"tax_amount": "0.50"}):
        r = await _patch(admin_client, inv, inv["lines"][0], **body)
        assert r.status_code == 200, r.text
        ln = _line(r)
        assert (ln["match_status"], ln["set_by_hand"]) == ("duplicate_billing", True)
        assert any("already billed" in b for b in r.json()["finalize_blockers"])
    fin = await admin_client.post(f"/api/v1/freight/invoices/{inv['id']}/finalize")
    assert fin.status_code == 422 and "already billed" in fin.json()["detail"]
    # Choosing (or keeping) the cost center is the decision; then it may go through.
    r = await _patch(admin_client, inv, inv["lines"][0], cost_center_id=str(world["qa_lab"]))
    assert (_line(r)["match_status"], _line(r)["set_by_hand"]) == ("manual", True)
    assert not any("already billed" in b for b in r.json()["finalize_blockers"])


async def test_auto_match_never_changes_a_line_set_by_hand(admin_client, world):
    inv = await _create(admin_client, world, "SBH-4", [_ship(X, "10.00")], "11.00")
    assert inv["lines"][0]["match_status"] == "unregistered"
    ln = _line(await _patch(admin_client, inv, inv["lines"][0], amount="11.00"))
    assert (ln["match_status"], ln["set_by_hand"]) == ("unregistered", True)
    # The line's number is registered afterwards; re-running Auto-match still
    # leaves the line a person changed exactly as it was (FRT-006).
    await _register(admin_client, world, X, "qa_lab")
    again = _line(await admin_client.post(f"/api/v1/freight/invoices/{inv['id']}/auto-match"))
    assert (again["match_status"], again["shipment_id"], again["set_by_hand"]) == ("unregistered", None, True)


async def test_a_line_nobody_changed_is_not_marked(admin_client, world):
    await _register(admin_client, world, A, "qa_lab")
    inv = await _create(admin_client, world, "SBH-5", [_ship(A, "10.00")], "10.00")
    again = _line(await admin_client.post(f"/api/v1/freight/invoices/{inv['id']}/auto-match"))
    assert (again["match_status"], again["set_by_hand"]) == ("auto", False)
