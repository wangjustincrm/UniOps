"""ISS-0358: New GR's own source of POs that can be received.

GR-P-001 lets every holder of `epms.gr.receive` record a receipt and GR-P-002
gives them a searchable PO field, but the field was filled from the general PO
list, which is empty without View PO — and Warehouse Staff has only View GR
(RM-019). GET /gr/receivable-pos (+ /{po_id} for a link that names the PO)
answers "which POs may THIS person record a receipt for", the same question
POST /gr answers; GET /gr/open-quantities follows it.

Without the permission nobody gains a PO: the requester / Service-Project Owner
of a service or project PR gets the ones they can open and confirm today.
"""
import uuid
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.po import PoLineItem, PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.vendor import Vendor
from tests.test_gr_create_authz import _client_for, _gr_payload, _grant_gr_receive, _user

URL = "/api/v1/gr/receivable-pos"

# What the New GR form shows or needs to build the request; nothing else
# (no budget code, no notes, no tax, no PR, no creator).
LIST_FIELDS = {"id", "number", "title", "type", "status", "currency", "total",
               "vendor_name", "expected_delivery"}
LINE_FIELDS = {"id", "description", "material_id", "qty", "received_qty", "unit", "unit_price"}


def _factory(engine):
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def _world(engine, *, base_role="requester", additional=None):
    """One PO per (type, status) that matters, plus service POs of the viewer."""
    t = uuid.uuid4().hex[:6]
    async with _factory(engine)() as db:
        await _grant_gr_receive(db)
        v = Vendor(code=f"V-{t}", name="Recv Vendor", category="Parts",
                   contact_name="C", contact_email="c@r.test")
        db.add(v)
        await db.flush()
        me = await _user(db, base_role=base_role, additional=additional)
        other = await _user(db, base_role="requester")
        buyer = await _user(db, base_role="procurement_officer")
        ids = {}

        async def po(name, type_, status, raised_by=None, owner=None):
            pr_id = None
            if raised_by is not None:
                pr = PurchaseRequest(number=f"PR-{t}-{name}", title=name, type=type_, status="approved",
                                     vendor_id=v.id, vendor_name=v.name, created_by=raised_by.id,
                                     owner_id=owner.id if owner else None)
                db.add(pr)
                await db.flush()
                pr_id = pr.id
            row = PurchaseOrder(number=f"PO-{t}-{name}", title=f"Order {name}", type=type_,
                                status=status, vendor_id=v.id, vendor_name=v.name, pr_id=pr_id,
                                created_by=buyer.id, total=Decimal("20"), budget_code="5001",
                                notes="internal")
            db.add(row)
            await db.flush()
            db.add(PoLineItem(po_id=row.id, description="Filter", qty=Decimal("2"), unit="EA",
                              unit_price=Decimal("10"), line_total=Decimal("20")))
            ids[name] = row.id

        for status in ("draft", "approved", "issued", "partially_received", "fully_received",
                       "nc_pending", "nc_milk", "closed", "cancelled"):
            await po(f"g-{status}", 2, status)
            await po(f"s-{status}", 4, status)
        await po("mine-service", 4, "approved", raised_by=me)
        await po("owned-project", 6, "issued", raised_by=other, owner=me)
        await po("mine-goods", 2, "issued", raised_by=me)
        # An owner named on a goods PR confirms nothing (crud.pr_owner).
        await po("owned-goods", 2, "issued", raised_by=other, owner=me)
        await po("mine-closed", 4, "closed", raised_by=me)
        await po("others-service", 4, "issued", raised_by=other)
        await db.commit()
    return t, me, ids


async def _names(client, t):
    r = await client.get(URL)
    assert r.status_code == 200, r.text
    return {i["number"].split(f"PO-{t}-", 1)[1] for i in r.json() if f"PO-{t}-" in i["number"]}


RECEIVABLE = {"g-issued", "g-partially_received", "s-approved", "s-issued", "s-partially_received",
              "mine-service", "owned-project", "mine-goods", "owned-goods", "others-service"}


async def test_warehouse_without_view_po_gets_every_receivable_po(test_engine):
    t, me, ids = await _world(test_engine, base_role="warehouse_staff")
    async with _client_for(me) as c:
        assert (await c.get("/api/v1/po")).json()["total"] == 0       # still no View PO
        assert (await c.get(f"/api/v1/po/{ids['g-issued']}")).status_code == 404
        assert await _names(c, t) == RECEIVABLE

        # … and a link that names the PO, through to the saved GR.
        r = await c.get(f"{URL}/{ids['g-issued']}")
        assert r.status_code == 200, r.text
        assert set(r.json()) == LIST_FIELDS | {"delivery_address", "line_items"}
        assert [set(li) for li in r.json()["line_items"]] == [LINE_FIELDS]
        q = await c.get("/api/v1/gr/open-quantities", params={"po_id": str(ids["g-issued"])})
        assert q.status_code == 200 and Decimal(q.json()[0]["open"]) == 2
        assert (await c.post("/api/v1/gr", json=_gr_payload(ids["g-issued"]))).status_code == 201


async def test_the_list_carries_only_what_the_form_needs(test_engine):
    t, me, _ = await _world(test_engine, base_role="warehouse_staff")
    async with _client_for(me) as c:
        rows = [i for i in (await c.get(URL)).json() if t in i["number"]]
    assert rows and all(set(i) == LIST_FIELDS for i in rows)


async def test_receive_goods_held_as_an_additional_role(test_engine):
    t, me, _ = await _world(test_engine, additional="warehouse_staff")
    async with _client_for(me) as c:
        assert await _names(c, t) == RECEIVABLE


async def test_a_po_that_cannot_be_received_is_named_with_its_status(test_engine):
    """The link in a reminder opened after somebody else received the goods:
    the form says why, in the words POST /gr would refuse it with."""
    _, me, ids = await _world(test_engine, base_role="warehouse_staff")
    async with _client_for(me) as c:
        r = await c.get(f"{URL}/{ids['g-fully_received']}")
        assert r.status_code == 409
        assert "fully received" in r.json()["detail"]
        # Nothing about such a PO is readable beyond that.
        q = await c.get("/api/v1/gr/open-quantities", params={"po_id": str(ids["g-fully_received"])})
        assert q.status_code == 404


async def test_without_the_permission_only_your_own_service_pos(test_engine):
    t, me, ids = await _world(test_engine)
    async with _client_for(me) as c:
        assert await _names(c, t) == {"mine-service", "owned-project"}
        for name in ("mine-service", "owned-project"):
            assert (await c.get(f"{URL}/{ids[name]}")).status_code == 200, name
            assert (await c.get("/api/v1/gr/open-quantities",
                                params={"po_id": str(ids[name])})).status_code == 200, name
            assert (await c.post("/api/v1/gr", json=_gr_payload(ids[name]))).status_code == 201, name
        # Visible to them, but only the warehouse records it: said, not hidden.
        assert (await c.get(f"{URL}/{ids['mine-goods']}")).status_code == 403
        # Not theirs at all: same 404 as GET /po/{id}.
        for name in ("g-issued", "others-service"):
            assert (await c.get(f"{URL}/{ids[name]}")).status_code == 404, name
            assert (await c.get("/api/v1/gr/open-quantities",
                                params={"po_id": str(ids[name])})).status_code == 404, name


async def test_roles_without_the_permission_gain_no_po(test_engine):
    """Every other default role: nothing from the new source, and nothing that
    POST /gr would refuse them."""
    for role in ("dept_manager", "gm", "opm", "procurement_manager", "ap_clerk", "finance_manager",
                 "vendor_manager", "supervisor", "auditor"):
        t, me, ids = await _world(test_engine, base_role=role)
        async with _client_for(me) as c:
            names = await _names(c, t)
            assert names <= {"mine-service", "owned-project"}, role
            for name in ("g-issued", "others-service"):
                assert (await c.get(f"{URL}/{ids[name]}")).status_code in (403, 404), (role, name)
                assert (await c.post("/api/v1/gr", json=_gr_payload(ids[name]))).status_code == 403


async def test_switching_view_po_off_keeps_todays_answer_for_an_owner(test_engine):
    """Without View PO an owner cannot open their PO today; the new source does
    not become a way round that."""
    t, me, ids = await _world(test_engine)
    async with _factory(test_engine)() as db:
        await db.execute(text("DELETE FROM role_permissions "
                              "WHERE role_code='requester' AND permission_key='view_po'"))
        await db.commit()
    async with _client_for(me) as c:
        assert await _names(c, t) == set()
        assert (await c.get(f"{URL}/{ids['owned-project']}")).status_code == 404


async def test_receive_goods_on_a_restricted_role_shows_no_po_beyond_its_scope(test_engine):
    """Access Control may give Receive Goods to Requester (the test site does):
    New GR then offers the POs they can open, not every open PO of the company."""
    t, me, ids = await _world(test_engine)
    async with _factory(test_engine)() as db:
        await db.execute(text("INSERT INTO role_permissions(role_code,permission_key) "
                              "VALUES ('requester','epms.gr.receive') ON CONFLICT DO NOTHING"))
        await db.commit()
    try:
        async with _client_for(me) as c:
            names = await _names(c, t)
            assert {"mine-service", "owned-project", "mine-goods"} <= names
            assert not names & {"g-issued", "s-approved", "others-service"}
            for name in names:
                assert (await c.get(f"/api/v1/po/{ids[name]}")).status_code == 200, name
            assert (await c.get(f"{URL}/{ids['mine-goods']}")).status_code == 200
            assert (await c.get(f"{URL}/{ids['g-issued']}")).status_code == 404
            assert (await c.get("/api/v1/gr/open-quantities",
                                params={"po_id": str(ids["g-issued"])})).status_code == 404
    finally:   # the matrix is shared by the whole test run
        async with _factory(test_engine)() as db:
            await db.execute(text("DELETE FROM role_permissions "
                                  "WHERE role_code='requester' AND permission_key='epms.gr.receive'"))
            await db.commit()
