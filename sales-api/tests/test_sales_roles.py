"""The Sales roles (user 2026-12-14; identity 0030_sales_roles): Viewer, Clerk, Admin beside Operator, through the real
check_permission (the definitions: parent chain, included_in) over a fake identity holding each role's keys as dev2 holds
them after 0030. Each refusal is paired with the same call let through for someone else, so a refusal never passes
because everyone is refused."""
from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.core import deps
from app.models.documents import Document, DocumentLink
from app.models.orders import Order
from app.platform.actors import SYSTEM_ACTOR
from app.platform.authorization import PermissionDenied
from app.platform.bulk_actions import ActionIn, run_action
from app.platform.errors import BusinessError
from app.schemas.orders import AddressIn, ManualLineIn, ManualOrderIn, ManualOrderSettings
from app.schemas.transfers import TransferIn
from app.services.inventory.transfer_actions import TRANSFER_ACTIONS
from app.services.inventory.transfer_views import TransferService
from app.services.orders.order_actions import ORDER_ACTIONS
from app.services.orders.order_settings import ManualOrderSettingsService
from app.services.orders.order_views import ManualOrderService, OrderService
from tests import acting
from tests.test_orders import env, shopify_order  # noqa: F401 — env is a fixture
from tests.test_outbound import edi as p4_edi  # noqa: F401 — a fixture (p7 needs it)
from tests.test_transfers import p7  # noqa: F401 — a fixture

READ, CUSTOMER = "sales.read", "sales.customer.read"
OPERATE, ORDER_CREATE = "sales.order.operate", "sales.order.create"
MANAGE, TRANSFER_CREATE = "sales.transfer.manage", "sales.transfer.create"
CONFIG = "sales.config"
# Each role's Sales keys on dev2 after identity 0030 (test_identity_0030 in identity-api holds the migration to it).
ROLE_KEYS = {
    "sales_operator": {READ, OPERATE, "sales.file.retry", MANAGE, "sales.inventory.adjust", "sales.invoice.manage", CUSTOMER,
                       ORDER_CREATE, TRANSFER_CREATE},
    "sales_finance": {READ, CUSTOMER, "sales.settle"},
    "sales_viewer": {READ, CUSTOMER},
    "sales_clerk": {READ, CUSTOMER, ORDER_CREATE, TRANSFER_CREATE},
    "sales_admin": {READ, CONFIG},
    "old_operator": {READ, OPERATE, MANAGE},  # an operator's keys without the new ones: held through included_in
    "reader": {READ},
}


def person(role: str, name: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(user_id=uuid.uuid4(), name=name or role, role=role, is_system=False)


OPERATOR, CLERK, CLERK2 = person("sales_operator"), person("sales_clerk", "Clerk A"), person("sales_clerk", "Clerk B")
VIEWER, ADMIN, OLD_OP, READER = person("sales_viewer"), person("sales_admin"), person("old_operator"), person("reader")


@pytest.fixture
def identity(monkeypatch):
    async def has_permission(session, user_id, role, key):  # noqa: ARG001
        return key in ROLE_KEYS.get(role, set())
    monkeypatch.setattr(deps, "has_permission", has_permission)


@pytest.fixture
def roles(env, identity):  # noqa: F811
    env.factory.permissions = deps.check_permission
    return env


def manual(ref="phone-1") -> ManualOrderIn:
    return ManualOrderIn(reason="Sample", partner_code="MAN", customer_reference=ref, carrier="Purolator",
                         ship_to=AddressIn(name="Staff shop", phone="613-555-0100", address1="1680 Venture Dr", city="Kingston",
                                           province="ON", zip="K7P 0E9"),
                         lines=[ManualLineIn(item_code="CF0092", quantity=Decimal(2), unit="CASE")])


async def made(t, who, ref="phone-1") -> int:
    async with t.factory(who) as u:
        o = await ManualOrderService(u).create(manual(ref))
        await u.commit()
        return o.id


async def order_action(t, who, action, oid, reason=None):
    async with t.factory(who) as u:
        r = await acting.one(u, ORDER_ACTIONS, action, oid, rt=SimpleNamespace(tasks=t.tasks), reason=reason)
        await u.commit()
        return r


async def status(t, oid) -> str:
    return (await t.q("SELECT fulfillment_status FROM sales_orders WHERE id = :i", i=oid))[0]["fulfillment_status"]


async def refused(coro, code: str) -> BusinessError:
    with pytest.raises(BusinessError) as e:
        await coro
    assert e.value.code == code, (e.value.code, e.value.message)
    return e.value


# ── the clerk's manual orders ────────────────────────────────────────────────

async def test_a_clerk_creates_edits_submits_and_cancels_its_own_manual_order(roles):
    async with roles.factory(CLERK) as u:
        assert (await ManualOrderService(u).preview(manual().lines))[0].qty_ea == 12
    oid = await made(roles, CLERK)
    async with roles.factory(CLERK) as u:
        o = await u.session.get(Order, oid)
        assert o.created_by == CLERK.user_id  # what "its own" reads: the audit trail wrote it from the actor
        await ManualOrderService(u).update(oid, manual("phone-1b"), o.version)
        await u.commit()
    await order_action(roles, CLERK, "submit_draft", oid)
    assert await status(roles, oid) == "Pending"
    async with roles.factory(CLERK) as u:  # the page offers Cancel order to it: its own, no 940 at the warehouse
        d = await OrderService(u).detail(oid)
        assert (d.mine, d.cancellable, d.own_cancel) == (True, True, True)
    await order_action(roles, CLERK, "cancel", oid, reason="customer called back")
    assert await status(roles, oid) == "Cancelled"
    draft = await made(roles, CLERK, "phone-2")
    await order_action(roles, CLERK, "cancel_draft", draft)
    assert await status(roles, draft) == "Cancelled"


async def test_a_clerk_is_refused_someone_else_s_order_which_its_creator_and_the_operator_may_change(roles):
    theirs = await made(roles, CLERK2, "theirs")
    async with roles.factory(CLERK) as u:
        o = await u.session.get(Order, theirs)
        with pytest.raises(PermissionDenied):
            await ManualOrderService(u).update(theirs, manual("mine now"), o.version)
        d = await OrderService(u).detail(theirs)
        assert (d.mine, d.own_cancel) == (False, False)
    for action in ("submit_draft", "cancel_draft"):
        await refused(order_action(roles, CLERK, action, theirs), "auth.forbidden")
    assert await status(roles, theirs) == "Draft"
    # let through: its creator edits it; the operator submits it and cancels it, though it made neither
    async with roles.factory(CLERK2) as u:
        await ManualOrderService(u).update(theirs, manual("theirs-b"), (await u.session.get(Order, theirs)).version)
        await u.commit()
    await order_action(roles, OPERATOR, "submit_draft", theirs)
    await refused(order_action(roles, CLERK, "cancel", theirs, reason="not mine"), "auth.forbidden")
    assert await status(roles, theirs) == "Pending"
    await order_action(roles, OPERATOR, "cancel", theirs, reason="the operator decides")
    assert await status(roles, theirs) == "Cancelled"


async def test_a_clerk_cannot_cancel_a_retailer_or_shopify_order_the_operator_can(roles):
    roles.shop.orders = [shopify_order(1, 9301)]
    await roles.pull()
    oid = (await roles.q("SELECT id FROM sales_orders WHERE source_order_number = '9301'"))[0]["id"]
    await refused(order_action(roles, CLERK, "cancel", oid, reason="not mine to cancel"), "auth.forbidden")
    await order_action(roles, OPERATOR, "cancel", oid, reason="the operator cancels it")
    assert await status(roles, oid) == "Cancelled"


async def _940(t, oid, file_status: str) -> None:
    async with t.factory(SYSTEM_ACTOR) as u:
        doc = Document(direction="OUT", origin="UNIOPS", system="RADIANT", kind="940_EDI", remote_name=f"{oid}-{file_status}.940",
                       sha256="0" * 64, file_status=file_status)
        u.session.add(doc)
        await u.session.flush()
        u.session.add(DocumentLink(document_id=doc.id, entity_type="order", entity_id=oid))
        await u.commit()


async def test_a_clerk_cancels_its_own_order_only_until_a_940_reaches_the_warehouse(roles):
    failed = await made(roles, CLERK, "failed-940")
    await order_action(roles, CLERK, "submit_draft", failed)
    await _940(roles, failed, "Failed")  # never left: still its to cancel
    await order_action(roles, CLERK, "cancel", failed, reason="wrong address")
    assert await status(roles, failed) == "Cancelled"
    for file_status in ("Sent", "Replaced", "Sending"):
        oid = await made(roles, CLERK, f"at-{file_status}")
        await order_action(roles, CLERK, "submit_draft", oid)
        await _940(roles, oid, file_status)
        async with roles.factory(CLERK) as u:
            assert (await OrderService(u).detail(oid)).own_cancel is False  # the page does not offer it
        await refused(order_action(roles, CLERK, "cancel", oid, reason="too late"), "order.940_at_warehouse")
        assert await status(roles, oid) == "Pending"
        if file_status == "Sent":  # let through: the operator, on the same order
            await order_action(roles, OPERATOR, "cancel", oid, reason="the warehouse was told")
            assert await status(roles, oid) == "Cancelled"


async def test_a_clerk_is_refused_every_other_order_action_which_the_operator_is_let_through(roles):
    others = sorted(a.id for a in ORDER_ACTIONS.actions.values() if a.permission == OPERATE)
    assert {"release_hold", "send_940", "replace_940", "confirm_delivery", "recheck", "reopen", "fulfil_in_shopify",
            "apply_part_945", "apply_more_945"} <= set(others)
    assert {a.id for a in ORDER_ACTIONS.actions.values() if a.permission == ORDER_CREATE} == {"cancel", "submit_draft", "cancel_draft"}
    oid = await made(roles, CLERK)
    for action in others:
        body = ActionIn(ids={oid: 1}, dry_run=True)
        for who in (CLERK, VIEWER):
            async with roles.factory(who) as u:
                with pytest.raises(PermissionDenied):
                    await run_action(u, ORDER_ACTIONS, action, body)
        for who in (OPERATOR, OLD_OP):  # admitted: past the permission, the record is looked for (here: none such)
            async with roles.factory(who) as u:
                out = await run_action(u, ORDER_ACTIONS, action, ActionIn(ids={999_999: 1}, dry_run=True))
                assert [(r.status, r.code) for r in out.results] == [("failed", "entity.not_found")], action


# ── transfers ────────────────────────────────────────────────────────────────

async def test_a_clerk_creates_and_sends_a_transfer_and_is_refused_cancel_and_resend(p7, identity):  # noqa: F811
    p7.factory.permissions = deps.check_permission
    body = TransferIn(from_warehouse_id=1, to_warehouse_id=2, lines=[{"item_code": "CF0092", "qty_ea": 600}])
    async with p7.factory(CLERK) as u:
        t = await TransferService(u).create(p7.tr, body)
        t = await TransferService(u).update(p7.tr, t.id, body.model_copy(update={"notes": "dock 2"}), t.version)
        await u.commit()
    async with p7.factory(CLERK) as u:
        assert (await acting.transfer(u, p7.tr, "ready", t.id)).status == "Ready To Send"
        await u.commit()
    for action in ("cancel", "resend", "release"):
        for who in (CLERK, VIEWER):
            async with p7.factory(who) as u:
                with pytest.raises(PermissionDenied):
                    await run_action(u, TRANSFER_ACTIONS, action, ActionIn(ids={t.id: 1}, dry_run=True))
    async with p7.factory(VIEWER) as u:
        with pytest.raises(PermissionDenied):
            await TransferService(u).create(p7.tr, body)
    # let through: the operator cancels it (and an operator of before 0030 still makes and sends one)
    async with p7.factory(OPERATOR) as u:
        assert (await acting.transfer(u, p7.tr, "cancel", t.id, reason="not needed")).status == "Cancelled"
        await u.commit()
    async with p7.factory(OLD_OP) as u:
        x = await TransferService(u).create(p7.tr, body)
        await u.commit()
    async with p7.factory(OLD_OP) as u:
        assert (await acting.transfer(u, p7.tr, "ready", x.id)).status == "Ready To Send"
        await u.commit()


# ── the viewer, the operator, the admin ──────────────────────────────────────

async def test_the_viewer_reads_customers_and_is_refused_every_write(roles):
    roles.shop.orders = [shopify_order(1, 9301)]
    await roles.pull()
    shop = (await roles.q("SELECT id FROM sales_orders WHERE source_order_number = '9301'"))[0]["id"]
    async with roles.factory(VIEWER) as u:
        seen = await OrderService(u).detail(shop)
    async with roles.factory(READER) as u:
        plain = await OrderService(u).detail(shop)
    assert seen.contact is not None and plain.contact is None  # the buyer's contact: sales.customer.read
    async with roles.factory(VIEWER) as u:
        with pytest.raises(PermissionDenied):
            await ManualOrderService(u).create(manual())
        with pytest.raises(PermissionDenied):
            await ManualOrderService(u).preview(manual().lines)
        with pytest.raises(PermissionDenied):
            await ManualOrderSettingsService(u).update(ManualOrderSettings())
    oid = await made(roles, CLERK)  # let through: the clerk makes it
    for action in ("submit_draft", "cancel_draft", "cancel"):
        async with roles.factory(VIEWER) as u:
            with pytest.raises(PermissionDenied):
                await run_action(u, ORDER_ACTIONS, action, ActionIn(ids={oid: 1}, dry_run=True))


async def test_the_operator_keeps_everything_but_configuration_which_the_admin_has(roles):
    for who in (OPERATOR, OLD_OP):
        oid = await made(roles, who)
        await order_action(roles, who, "submit_draft", oid)
        assert await status(roles, oid) == "Pending"
    async with roles.factory(OPERATOR) as u:
        with pytest.raises(PermissionDenied):
            await ManualOrderSettingsService(u).update(ManualOrderSettings())
        assert not await deps.check_permission(u.session, OPERATOR, CONFIG)
    async with roles.factory(ADMIN) as u:
        await ManualOrderSettingsService(u).update(ManualOrderSettings(ltl_from_lb=200))
        await u.commit()
    async with roles.factory(ADMIN) as u:
        assert (await ManualOrderSettingsService(u).get()).ltl_from_lb == 200
        with pytest.raises(PermissionDenied):  # configuration only: no order work
            await ManualOrderService(u).create(manual())
    keys = sorted(ROLE_KEYS["sales_operator"] | {CONFIG, "sales.settle"})
    held = {k: await deps.check_permission(SimpleNamespace(info={}), OPERATOR, k) for k in keys}
    assert {k for k, v in held.items() if not v} == {CONFIG, "sales.settle"}  # settle was never the operator's


async def test_the_list_says_which_manual_orders_are_mine(roles):
    mine, theirs = await made(roles, CLERK, "a"), await made(roles, CLERK2, "b")
    async with roles.factory(CLERK) as u:
        reads = [OrderService(u).to_read(await u.session.get(Order, i)) for i in (mine, theirs)]
    assert [r.mine for r in reads] == [True, False]  # the row's Submit: its creator's key, or the operator's
    async with roles.factory(OPERATOR) as u:
        assert OrderService(u).to_read(await u.session.get(Order, mine)).mine is False
