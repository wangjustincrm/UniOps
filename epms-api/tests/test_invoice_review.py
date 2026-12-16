"""被指派人 match 的偏差复核流。"""
import uuid

import pytest
from sqlalchemy import select

from tests.test_invoice_assign import (
    INV_URL, _client_for_user, _make_invoice, _make_po, _make_user, _make_vendor,
    _give_po_to, _open_match_task,
)
from tests.test_invoice_exception_task import _exception_task


async def _open_review_task(invoice_id):
    import app.db.session as session_module
    from app.models.task import Task
    async with session_module.AsyncSessionLocal() as db:
        return (await db.execute(select(Task).where(
            Task.type == "review_match",
            Task.document_id == uuid.UUID(invoice_id),
            Task.is_completed.is_(False),
        ))).scalar_one_or_none()


async def _assigned_variance_match(admin_client, *, code, number, amount="900.00"):
    """搭台:PO 1000,发票 900(有偏差),指派并由被指派人 match。返回 (inv, assignee)。"""
    v = await _make_vendor(admin_client, code)
    po = await _make_po(admin_client, v["id"],
                        [{"description": "A", "qty": "1", "unit": "EA", "unit_price": "1000.00"}])
    inv = await _make_invoice(admin_client, v["id"], number=number, amount=amount,
                              lines=[{"description": "L", "quantity": "1",
                                      "unit_price": amount, "line_total": amount}])
    assignee = await _make_user()
    await _give_po_to(po["id"], assignee)  # ISS-0173: own POs only
    await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match", json={"user_id": str(assignee)})
    async with await _client_for_user(assignee) as c:
        r = await c.post(f"{INV_URL}/{inv['id']}/match", json={"allocations": [
            {"invoice_line_id": inv["line_items"][0]["id"], "po_id": po["id"],
             "po_line_id": po["line_items"][0]["id"],
             "allocated_amount": amount, "allocated_tax": "0.00"}]})
        assert r.status_code == 200, r.text
        inv = r.json()
    return inv, assignee


@pytest.mark.asyncio
async def test_assignee_variance_goes_to_review(admin_client):
    inv, _ = await _assigned_variance_match(admin_client, code="VND-REV-01", number="REV-001")
    assert inv["status"] == "match_review"
    assert await _open_match_task(inv["id"]) is None          # match 任务完成
    review = await _open_review_task(inv["id"])
    assert review is not None
    # Whole-branch review finding 7: this branch deliberately removed pinning
    # the review task to one assigner — that's what bypassed the AP shared
    # mailbox. Role-pool task, not a personal assignment.
    assert review.assigned_role == "ap_clerk"
    assert review.assigned_user_id is None


@pytest.mark.asyncio
async def test_review_approve_lands_by_tolerance(admin_client):
    inv, _ = await _assigned_variance_match(admin_client, code="VND-REV-02", number="REV-002")
    r = await admin_client.post(f"{INV_URL}/{inv['id']}/match-review", json={"action": "approve"})
    assert r.status_code == 200, r.text
    # 少开(-10%)不再是 exception:部分开票放行(2026-07-10 规则),approve → matched
    assert r.json()["status"] == "matched"
    assert await _open_review_task(inv["id"]) is None


@pytest.mark.asyncio
async def test_review_approve_overbilled_lands_exception(admin_client):
    """超开(+20%)approve 后仍按容差拦截 → exception。"""
    inv, _ = await _assigned_variance_match(admin_client, code="VND-REV-08",
                                            number="REV-008", amount="1200.00")
    assert inv["status"] == "match_review"
    r = await admin_client.post(f"{INV_URL}/{inv['id']}/match-review", json={"action": "approve"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "exception"


@pytest.mark.asyncio
async def test_review_approve_overbilled_creates_exception_task(admin_client):
    """Whole-branch review finding 3: the delegate → AP-confirms → exception
    route is the one this branch exists to serve, and the existing exception
    tests (test_invoice_exception_task.py) all match directly as admin_client
    — they never reach match_review at all, so they couldn't have caught this.
    A delegate's over-tolerance match (require_review gate) lands in
    match_review first; AP approving it in the review panel must raise the
    same AP-pool resolve_exception task a direct over-tolerance match does."""
    inv, _ = await _assigned_variance_match(admin_client, code="VND-REV-09",
                                            number="REV-009", amount="1200.00")
    assert inv["status"] == "match_review"
    assert await _exception_task(inv["id"]) is None    # not raised at match_review time

    r = await admin_client.post(f"{INV_URL}/{inv['id']}/match-review", json={"action": "approve"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "exception"

    task = await _exception_task(inv["id"])
    assert task is not None, "approving into exception via match-review must raise an AP task"
    assert task.assigned_role == "ap_clerk"
    assert task.assigned_user_id is None, "role pool, so it hits the AP shared mailbox"
    assert task.document_type == "invoice"


@pytest.mark.asyncio
async def test_review_reject_returns_unmatched_and_recreates_task(admin_client):
    inv, assignee = await _assigned_variance_match(admin_client, code="VND-REV-03", number="REV-003")
    r = await admin_client.post(f"{INV_URL}/{inv['id']}/match-review",
                                json={"action": "reject", "note": "Wrong PO line"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "unmatched"
    task = await _open_match_task(inv["id"])
    assert task is not None and task.assigned_user_id == assignee
    assert "Wrong PO line" in (task.description or "")
    assert await _open_review_task(inv["id"]) is None


@pytest.mark.asyncio
async def test_review_reject_requires_note(admin_client):
    inv, _ = await _assigned_variance_match(admin_client, code="VND-REV-04", number="REV-004")
    r = await admin_client.post(f"{INV_URL}/{inv['id']}/match-review", json={"action": "reject"})
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_match_locked_while_in_review(admin_client):
    inv, _ = await _assigned_variance_match(admin_client, code="VND-REV-05", number="REV-005")
    r = await admin_client.post(f"{INV_URL}/{inv['id']}/match", json={"po_id": str(uuid.uuid4())})
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_review_approve_within_tolerance_matched(admin_client):
    """容差放宽到 15% 时,-10% 偏差的 approve → matched(而非 exception)。"""
    import app.db.session as session_module
    from decimal import Decimal
    from app.crud import config as config_crud

    from sqlalchemy import update as sa_update
    from app.models.config import CompanyConfig as CompanyConfigModel

    async with session_module.AsyncSessionLocal() as db:
        cfg = await config_crud.get_or_create(db)
        original = cfg.invoice_match_tolerance_pct
        await db.commit()

    async with session_module.AsyncSessionLocal() as db:
        await db.execute(
            sa_update(CompanyConfigModel).values(invoice_match_tolerance_pct=Decimal("15"))
        )
        await db.commit()
    try:
        inv, _ = await _assigned_variance_match(admin_client, code="VND-REV-07", number="REV-007")
        assert inv["status"] == "match_review"
        r = await admin_client.post(f"{INV_URL}/{inv['id']}/match-review", json={"action": "approve"})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "matched"
        assert await _open_review_task(inv["id"]) is None
    finally:
        async with session_module.AsyncSessionLocal() as db:
            await db.execute(
                sa_update(CompanyConfigModel).values(invoice_match_tolerance_pct=original)
            )
            await db.commit()


@pytest.mark.asyncio
async def test_ap_direct_match_unaffected(admin_client):
    """AP 自己少开 match → 部分开票放行落 matched,且不进 review。"""
    v = await _make_vendor(admin_client, "VND-REV-06")
    po = await _make_po(admin_client, v["id"],
                        [{"description": "A", "qty": "1", "unit": "EA", "unit_price": "1000.00"}])
    inv = await _make_invoice(admin_client, v["id"], number="REV-006", amount="900.00",
                              lines=[{"description": "L", "quantity": "1",
                                      "unit_price": "900.00", "line_total": "900.00"}])
    r = await admin_client.post(f"{INV_URL}/{inv['id']}/match", json={"allocations": [
        {"invoice_line_id": inv["line_items"][0]["id"], "po_id": po["id"],
         "po_line_id": po["line_items"][0]["id"],
         "allocated_amount": "900.00", "allocated_tax": "0.00"}]})
    assert r.json()["status"] == "matched"   # 少开放行(部分开票);超开场景见 allocations 测试


async def _grant_additional_role(user_id, role_code):
    """user_roles grant, plus the phase-2 `epms.invoice.match` key for
    ap_clerk in the shadow authz tables (idempotent — conftest's default
    matrix seeds only the phase-1 keys; prod gets it from identity's
    seed_phase2_keys.py)."""
    import app.db.session as session_module
    from sqlalchemy import text
    async with session_module.AsyncSessionLocal() as db:
        await db.execute(text(
            "INSERT INTO permission_defs(key,module,label,sort) "
            "VALUES ('epms.invoice.match','epms','Match Invoices',100) ON CONFLICT (key) DO NOTHING"))
        await db.execute(text(
            "INSERT INTO role_permissions(role_code,permission_key) "
            "VALUES ('ap_clerk','epms.invoice.match') ON CONFLICT DO NOTHING"))
        await db.execute(text(
            "INSERT INTO user_roles(user_id, role_code) VALUES (:u, :r) ON CONFLICT DO NOTHING"),
            {"u": str(user_id), "r": role_code})
        await db.commit()


@pytest.mark.asyncio
async def test_additional_ap_clerk_counts_as_ap(admin_client):
    """Primary requester + ap_clerk as an ADDITIONAL role is AP staff: can
    match an invoice nobody assigned them, the match skips review, and they
    can confirm another assignee's match_review. A plain requester on the
    same invoice is still refused (the denial half — admission alone would
    pass if the gate let everyone through)."""
    v = await _make_vendor(admin_client, "VND-REV-AR")
    po = await _make_po(admin_client, v["id"],
                        [{"description": "A", "qty": "1", "unit": "EA", "unit_price": "1000.00"}])
    inv = await _make_invoice(admin_client, v["id"], number="REV-AR1", amount="900.00",
                              lines=[{"description": "L", "quantity": "1",
                                      "unit_price": "900.00", "line_total": "900.00"}])
    body = {"allocations": [
        {"invoice_line_id": inv["line_items"][0]["id"], "po_id": po["id"],
         "po_line_id": po["line_items"][0]["id"],
         "allocated_amount": "900.00", "allocated_tax": "0.00"}]}

    plain = await _make_user()
    async with await _client_for_user(plain) as c:
        r = await c.post(f"{INV_URL}/{inv['id']}/match", json=body)
        assert r.status_code == 403, r.text

    ap = await _make_user()
    await _grant_additional_role(ap, "ap_clerk")
    async with await _client_for_user(ap) as c:
        r = await c.post(f"{INV_URL}/{inv['id']}/match", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "matched"   # AP match — no review hop

    reviewed, _ = await _assigned_variance_match(admin_client, code="VND-REV-AR2", number="REV-AR2")
    assert reviewed["status"] == "match_review"
    async with await _client_for_user(plain) as c:
        r = await c.post(f"{INV_URL}/{reviewed['id']}/match-review", json={"action": "approve"})
        assert r.status_code == 403, r.text
    async with await _client_for_user(ap) as c:
        r = await c.post(f"{INV_URL}/{reviewed['id']}/match-review", json={"action": "approve"})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "matched"
