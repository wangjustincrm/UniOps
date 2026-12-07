"""Match-PO 指派:端点、改派、通知任务。"""
import uuid

import pytest
from sqlalchemy import select

INV_URL = "/api/v1/invoices"
VENDOR_URL = "/api/v1/vendors"
PO_URL = "/api/v1/po"


async def _make_vendor(client, code):
    r = await client.post(VENDOR_URL, json={
        "code": code, "name": "Assign Vendor", "category": "Parts",
        "contact_name": "X", "contact_email": "x@x.com",
        "payment_terms": "net30", "currency": "CAD",
    })
    r.raise_for_status()
    return r.json()


async def _make_po(client, vendor_id, lines):
    po = await client.post(PO_URL, json={
        "title": "Assign PO", "type": 2, "vendor_id": vendor_id,
        "currency": "CAD", "tax_rate": "0.13", "line_items": lines,
    })
    po.raise_for_status()
    return po.json()


async def _make_invoice(client, vendor_id, *, number, amount="1000.00", lines=None):
    r = await client.post(INV_URL, json={
        "vendor_id": vendor_id, "vendor_invoice_number": number,
        "amount": amount, "tax_amount": "0.00", "currency": "CAD",
        "invoice_date": "2026-07-09", "due_date": "2026-08-08",
        "line_items": lines or [{"description": "L1", "quantity": "1",
                                 "unit_price": amount, "line_total": amount}],
    })
    assert r.status_code == 201, r.text
    return r.json()


async def _make_user(role="requester"):
    """直接建一个激活用户,返回其 id(指派对象)。"""
    import app.db.session as session_module
    from app.models.user import User
    uid = uuid.uuid4()
    async with session_module.AsyncSessionLocal() as db:
        db.add(User(id=uid,
                    email=f"{uid.hex[:8]}@test.local",
                    full_name="Assignee Test",
                    role=role, is_active=True, hashed_password="x"))
        await db.commit()
    return uid


async def _open_match_task(invoice_id):
    import app.db.session as session_module
    from app.models.task import Task
    async with session_module.AsyncSessionLocal() as db:
        return (await db.execute(select(Task).where(
            Task.type == "match_invoice",
            Task.document_id == uuid.UUID(invoice_id),
            Task.is_completed.is_(False),
        ))).scalar_one_or_none()


@pytest.mark.asyncio
async def test_assign_match_creates_task(admin_client):
    v = await _make_vendor(admin_client, "VND-ASSIGN-01")
    inv = await _make_invoice(admin_client, v["id"], number="ASSIGN-001")
    assignee = await _make_user()

    r = await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match",
                                json={"user_id": str(assignee)})
    assert r.status_code == 200, r.text

    task = await _open_match_task(inv["id"])
    assert task is not None
    assert task.assigned_user_id == assignee
    assert task.created_by is not None          # assigner 记录在 created_by
    assert task.document_number == inv["internal_ref"]


@pytest.mark.asyncio
async def test_assign_match_reassigns_existing_task(admin_client):
    v = await _make_vendor(admin_client, "VND-ASSIGN-02")
    inv = await _make_invoice(admin_client, v["id"], number="ASSIGN-002")
    first, second = await _make_user(), await _make_user()

    await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match", json={"user_id": str(first)})
    r = await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match", json={"user_id": str(second)})
    assert r.status_code == 200

    task = await _open_match_task(inv["id"])
    assert task.assigned_user_id == second      # 改派,不是第二条任务
    import app.db.session as session_module
    from app.models.task import Task
    async with session_module.AsyncSessionLocal() as db:
        n = len((await db.execute(select(Task).where(
            Task.type == "match_invoice",
            Task.document_id == uuid.UUID(inv["id"]),
        ))).scalars().all())
    assert n == 1


@pytest.mark.asyncio
async def test_assign_match_requires_ap_role(requester_client, admin_client):
    v = await _make_vendor(admin_client, "VND-ASSIGN-03")
    inv = await _make_invoice(admin_client, v["id"], number="ASSIGN-003")
    r = await requester_client.post(f"{INV_URL}/{inv['id']}/assign-match",
                                    json={"user_id": str(uuid.uuid4())})
    assert r.status_code == 403


async def _ensure_company_config():
    """Seed the singleton CompanyConfig so GET endpoints' view_invoice perm is on.
    Idempotent — safe to call multiple times."""
    import app.db.session as session_module
    from app.crud import config as config_crud
    async with session_module.AsyncSessionLocal() as db:
        await config_crud.get_or_create(db)
        await db.commit()


async def _client_for_user(user_id, role="requester"):
    """Give specified user_id a logged-in client (uses create_access_token directly)."""
    from httpx import ASGITransport, AsyncClient
    from app.core.security import create_access_token
    from app.main import create_app
    token = create_access_token(str(user_id), role)
    app = create_app()
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {token}"},
    )


@pytest.mark.asyncio
async def test_assignee_can_match_and_see_invoice(admin_client):
    await _ensure_company_config()
    v = await _make_vendor(admin_client, "VND-ASSIGN-05")
    po = await _make_po(admin_client, v["id"],
                        [{"description": "A", "qty": "1", "unit": "EA", "unit_price": "1000.00"}])
    inv = await _make_invoice(admin_client, v["id"], number="ASSIGN-005")
    assignee = await _make_user()
    await _give_po_to(po["id"], assignee)
    await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match", json={"user_id": str(assignee)})

    async with await _client_for_user(assignee) as c:
        # visibility: detail no longer 404s
        assert (await c.get(f"{INV_URL}/{inv['id']}")).status_code == 200
        # list includes this invoice
        listed = (await c.get(INV_URL)).json()
        assert any(i["id"] == inv["id"] for i in listed["items"])
        # authorisation: zero-variance match succeeds
        r = await c.post(f"{INV_URL}/{inv['id']}/match", json={"allocations": [
            {"invoice_line_id": inv["line_items"][0]["id"], "po_id": po["id"],
             "po_line_id": po["line_items"][0]["id"],
             "allocated_amount": "1000.00", "allocated_tax": "0.00"}]})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "matched"

    # match task auto-completed (Task 6 implements this; assertion may still fail
    # until Task 6 is merged — intentional per task-5 scope)
    task = await _open_match_task(inv["id"])
    assert task is None


@pytest.mark.asyncio
async def test_user_without_task_still_403(admin_client):
    v = await _make_vendor(admin_client, "VND-ASSIGN-06")
    po = await _make_po(admin_client, v["id"],
                        [{"description": "A", "qty": "1", "unit": "EA", "unit_price": "1000.00"}])
    inv = await _make_invoice(admin_client, v["id"], number="ASSIGN-006")
    stranger = await _make_user()
    async with await _client_for_user(stranger) as c:
        r = await c.post(f"{INV_URL}/{inv['id']}/match", json={"allocations": [
            {"invoice_line_id": inv["line_items"][0]["id"], "po_id": po["id"],
             "po_line_id": po["line_items"][0]["id"],
             "allocated_amount": "1000.00", "allocated_tax": "0.00"}]})
        assert r.status_code == 403


@pytest.mark.asyncio
async def test_assign_match_rejects_matched_invoice(admin_client):
    v = await _make_vendor(admin_client, "VND-ASSIGN-04")
    po = await _make_po(admin_client, v["id"],
                        [{"description": "A", "qty": "1", "unit": "EA", "unit_price": "1000.00"}])
    inv = await _make_invoice(admin_client, v["id"], number="ASSIGN-004")
    inv_line = inv["line_items"][0]["id"]
    await admin_client.post(f"{INV_URL}/{inv['id']}/match", json={"allocations": [
        {"invoice_line_id": inv_line, "po_id": po["id"],
         "po_line_id": po["line_items"][0]["id"],
         "allocated_amount": "1000.00", "allocated_tax": "0.00"}]})
    r = await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match",
                                json={"user_id": str(await _make_user())})
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_response_surfaces_assignee(admin_client):
    v = await _make_vendor(admin_client, "VND-ASSIGN-07")
    inv = await _make_invoice(admin_client, v["id"], number="ASSIGN-007")
    assignee = await _make_user()
    await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match", json={"user_id": str(assignee)})

    detail = (await admin_client.get(f"{INV_URL}/{inv['id']}")).json()
    assert detail["match_assignee_id"] == str(assignee)
    assert detail["match_assignee_name"] == "Assignee Test"

    listed = (await admin_client.get(INV_URL, params={"search": "ASSIGN-007"})).json()
    row = next(i for i in listed["items"] if i["id"] == inv["id"])
    assert row["match_assignee_id"] == str(assignee)


@pytest.mark.asyncio
async def test_ap_direct_match_completes_assignee_task(admin_client):
    v = await _make_vendor(admin_client, "VND-ASSIGN-08")
    po = await _make_po(admin_client, v["id"],
                        [{"description": "A", "qty": "1", "unit": "EA", "unit_price": "1000.00"}])
    inv = await _make_invoice(admin_client, v["id"], number="ASSIGN-008")
    assignee = await _make_user()
    await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match", json={"user_id": str(assignee)})

    r = await admin_client.post(f"{INV_URL}/{inv['id']}/match", json={"allocations": [
        {"invoice_line_id": inv["line_items"][0]["id"], "po_id": po["id"],
         "po_line_id": po["line_items"][0]["id"],
         "allocated_amount": "1000.00", "allocated_tax": "0.00"}]})
    assert r.status_code == 200
    assert await _open_match_task(inv["id"]) is None   # assignee's task not orphaned


@pytest.mark.asyncio
async def test_delete_completes_open_match_task(admin_client):
    v = await _make_vendor(admin_client, "VND-ASSIGN-09")
    inv = await _make_invoice(admin_client, v["id"], number="ASSIGN-009")
    assignee = await _make_user()
    await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match", json={"user_id": str(assignee)})

    r = await admin_client.delete(f"{INV_URL}/{inv['id']}")
    assert r.status_code == 204
    assert await _open_match_task(inv["id"]) is None


@pytest.mark.asyncio
async def test_assignee_keeps_detail_visibility_after_match(admin_client):
    await _ensure_company_config()
    v = await _make_vendor(admin_client, "VND-ASSIGN-10")
    po = await _make_po(admin_client, v["id"],
                        [{"description": "A", "qty": "1", "unit": "EA", "unit_price": "1000.00"}])
    inv = await _make_invoice(admin_client, v["id"], number="ASSIGN-010")
    assignee = await _make_user()
    await _give_po_to(po["id"], assignee)
    await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match", json={"user_id": str(assignee)})
    async with await _client_for_user(assignee) as c:
        r = await c.post(f"{INV_URL}/{inv['id']}/match", json={"allocations": [
            {"invoice_line_id": inv["line_items"][0]["id"], "po_id": po["id"],
             "po_line_id": po["line_items"][0]["id"],
             "allocated_amount": "1000.00", "allocated_tax": "0.00"}]})
        assert r.status_code == 200
        # task completed, but the matcher still sees what they acted on
        assert (await c.get(f"{INV_URL}/{inv['id']}")).status_code == 200


# ── Match candidates + decline(指派人无 PO scope 时的死锁修复)────────────────

async def _set_po_status(po_id, status):
    import app.db.session as session_module
    from sqlalchemy import update as sa_update
    from app.models.po import PurchaseOrder
    async with session_module.AsyncSessionLocal() as db:
        await db.execute(sa_update(PurchaseOrder)
                         .where(PurchaseOrder.id == uuid.UUID(po_id)).values(status=status))
        await db.commit()


async def _give_po_to(po_id, user_id):
    """Make `user_id` the PO's creator. A non-AP matcher only gets their own
    and their department's POs (ISS-0173), so a test whose assignee matches an
    admin-made PO hands it to them first."""
    import app.db.session as session_module
    from sqlalchemy import update as sa_update
    from app.models.po import PurchaseOrder
    async with session_module.AsyncSessionLocal() as db:
        await db.execute(sa_update(PurchaseOrder)
                         .where(PurchaseOrder.id == uuid.UUID(po_id)).values(created_by=user_id))
        await db.commit()


@pytest.mark.asyncio
async def test_assignee_sees_match_candidates(admin_client):
    """被指派人能拿到该发票供应商的开放 PO 候选(状态 / 供应商过滤)。
    ISS-0173 起非 AP 只看自己的和本部门的 PO —— 这里把 PO 都交给被指派人,
    只测状态和供应商过滤;范围规则见 test_match_scope_own_dept.py。"""
    v = await _make_vendor(admin_client, "VND-CAND-01")
    other = await _make_vendor(admin_client, "VND-CAND-02")
    po_ok = await _make_po(admin_client, v["id"],
                           [{"description": "A", "qty": "1", "unit": "EA", "unit_price": "100.00"}])
    po_draft = await _make_po(admin_client, v["id"],
                              [{"description": "B", "qty": "1", "unit": "EA", "unit_price": "50.00"}])
    po_closed = await _make_po(admin_client, v["id"],
                               [{"description": "D", "qty": "1", "unit": "EA", "unit_price": "60.00"}])
    po_other = await _make_po(admin_client, other["id"],
                              [{"description": "C", "qty": "1", "unit": "EA", "unit_price": "70.00"}])
    await _set_po_status(po_ok["id"], "issued")
    await _set_po_status(po_other["id"], "issued")
    await _set_po_status(po_closed["id"], "closed")
    inv = await _make_invoice(admin_client, v["id"], number="CAND-001", amount="100.00")
    assignee = await _make_user()
    for p in (po_ok, po_draft, po_closed, po_other):
        await _give_po_to(p["id"], assignee)
    await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match", json={"user_id": str(assignee)})

    async with await _client_for_user(assignee) as c:
        r = await c.get(f"{INV_URL}/{inv['id']}/match-candidates")
        assert r.status_code == 200, r.text
        items = r.json()["items"]
        ids = {p["id"] for p in items}
        assert po_ok["id"] in ids          # 同 vendor + issued
        assert po_draft["id"] not in ids   # draft 不可匹配
        assert po_closed["id"] not in ids  # closed 不进候选(僵尸 PO 治理)
        assert po_other["id"] not in ids   # 其他 vendor
        assert items[0]["line_items"]      # 带行,供分摊面板用

    stranger = await _make_user()
    async with await _client_for_user(stranger) as c:
        assert (await c.get(f"{INV_URL}/{inv['id']}/match-candidates")).status_code == 403


@pytest.mark.asyncio
async def test_decline_match_bounces_back_to_assigner(admin_client):
    v = await _make_vendor(admin_client, "VND-DECL-01")
    inv = await _make_invoice(admin_client, v["id"], number="DECL-001")
    assignee = await _make_user()
    await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match", json={"user_id": str(assignee)})
    task_before = await _open_match_task(inv["id"])
    assigner_id = task_before.created_by

    async with await _client_for_user(assignee) as c:
        assert (await c.post(f"{INV_URL}/{inv['id']}/decline-match",
                             json={"note": "  "})).status_code == 422
        r = await c.post(f"{INV_URL}/{inv['id']}/decline-match",
                         json={"note": "I do not know this vendor's POs"})
        assert r.status_code == 200, r.text

    task = await _open_match_task(inv["id"])
    assert task is not None
    assert task.assigned_user_id == assigner_id            # 退回给指派人
    assert "do not know this vendor" in (task.description or "")

    stranger = await _make_user()
    async with await _client_for_user(stranger) as c:
        assert (await c.post(f"{INV_URL}/{inv['id']}/decline-match",
                             json={"note": "x"})).status_code == 403


@pytest.mark.asyncio
async def test_match_candidates_carry_already_allocated(admin_client):
    """候选 PO line 带其他发票的历史已分摊额(真实 Remaining 的数据源)。"""
    v = await _make_vendor(admin_client, "VND-CAND-ALLOC-01")
    po = await _make_po(admin_client, v["id"],
                        [{"description": "5 units", "qty": "5", "unit": "EA", "unit_price": "40.00"}])
    await _set_po_status(po["id"], "issued")
    line_id = po["line_items"][0]["id"]

    # 发票 A 部分开票 120(matched,新规则下少开放行)
    inv_a = await _make_invoice(admin_client, v["id"], number="CAND-ALLOC-A", amount="120.00",
                                lines=[{"description": "part", "quantity": "1",
                                        "unit_price": "120.00", "line_total": "120.00"}])
    r = await admin_client.post(f"{INV_URL}/{inv_a['id']}/match", json={"allocations": [
        {"invoice_line_id": inv_a["line_items"][0]["id"], "po_id": po["id"],
         "po_line_id": line_id, "allocated_amount": "120.00", "allocated_tax": "0.00"}]})
    assert r.json()["status"] == "matched"

    # 发票 B 的候选:该 line 应显示已被(其他发票)分摊 120
    inv_b = await _make_invoice(admin_client, v["id"], number="CAND-ALLOC-B", amount="80.00",
                                lines=[{"description": "rest", "quantity": "1",
                                        "unit_price": "80.00", "line_total": "80.00"}])
    r = await admin_client.get(f"{INV_URL}/{inv_b['id']}/match-candidates")
    assert r.status_code == 200, r.text
    item = next(p for p in r.json()["items"] if p["id"] == po["id"])
    line = next(l for l in item["line_items"] if l["id"] == line_id)
    assert line["already_allocated"] == "120.00"

    # 排除自身:发票 A 自己再看候选(例如改配后重匹),不应把自己的 120 算进去
    r = await admin_client.get(f"{INV_URL}/{inv_a['id']}/match-candidates")
    item = next(p for p in r.json()["items"] if p["id"] == po["id"])
    line = next(l for l in item["line_items"] if l["id"] == line_id)
    assert line["already_allocated"] in (None, "0", "0.00")


@pytest.mark.asyncio
async def test_reassign_notifies_new_assignee_not_previous(admin_client, monkeypatch):
    """改派后,通知邮件必须发给【新】被指派人,而不是上一个。

    原先是 fire-and-forget 竞态(后台读到改派前的 assigned_user_id)。现在由
    outbox 通知器(app/tasks/task_notifier.py)发信:改派把任务重新排队
    (queue_task_notification → notified_at=NULL),通知器按**已提交**的指派人
    解析收件人。这里两次都让通知器真跑一轮,断言首派发给第一人、改派发给第二人。
    """
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import update as sa_update

    import app.services.email as email_mod
    import app.db.session as session_module
    from app.crud.config import get_or_create as get_config
    from app.models.config import CompanyConfig
    from app.models.notification_log import NotificationLog
    from app.models.task import Task
    from app.tasks import task_notifier

    async def _fake_send_email(to, subject, html, **kw):  # 无 SMTP:直接“成功”,避免重试延迟
        return None
    monkeypatch.setattr(email_mod, "send_email", _fake_send_email)

    await _ensure_company_config()   # 通知需要 CompanyConfig(default_channel=email_only)
    async with session_module.AsyncSessionLocal() as db:
        cfg = await get_config(db)
        ns = {**(cfg.notification_settings or {}),
              "task_notifier_started_at": "2026-10-08T00:00:00+00:00"}
        ns.pop("task_notifications", None)        # match_invoice: default ON, immediate
        await db.execute(sa_update(CompanyConfig).values(notification_settings=ns))
        await db.commit()

    async def _notifier_pass(task_id):
        # Let the row "settle" (SETTLE window) and run the notifier to completion.
        async with session_module.AsyncSessionLocal() as db:
            await db.execute(sa_update(Task).where(Task.id == task_id).values(
                updated_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
            await db.commit()
        for _ in range(100):
            if await task_notifier.run_once() < task_notifier.BATCH:
                break

    async def _logged_users(task_id):
        async with session_module.AsyncSessionLocal() as db:
            logs = (await db.execute(
                select(NotificationLog)
                .where(NotificationLog.task_id == task_id)
                .order_by(NotificationLog.sent_at)
            )).scalars().all()
        return [log.user_id for log in logs]

    v = await _make_vendor(admin_client, "VND-ASSIGN-NOTIF")
    inv = await _make_invoice(admin_client, v["id"], number="ASSIGN-NOTIF")
    first, second = await _make_user(), await _make_user()

    await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match", json={"user_id": str(first)})
    task = await _open_match_task(inv["id"])
    await _notifier_pass(task.id)
    assert await _logged_users(task.id) == [first]

    await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match", json={"user_id": str(second)})
    task = await _open_match_task(inv["id"])
    await _notifier_pass(task.id)
    users = await _logged_users(task.id)
    assert second in users, "改派后新被指派人从未收到通知(收件人解析到了旧值)"
    # 最后一次通知应当发给新被指派人,且旧被指派人没有被再通知一次
    assert users[-1] == second
    assert users.count(first) == 1


# ── Whole-branch review (D): the assignment task's copy was hard-coded PO
# wording. On the agreement route there are no PO lines and no allocation
# step, so the assignee was told to do a thing that does not exist — the same
# defect as the review_match copy Task 5 fixed one function over. ────────

@pytest.mark.asyncio
async def test_assign_match_keeps_po_wording_when_no_agreement_is_linked(admin_client):
    # The default must stay PO wording: assignment is allowed while the
    # invoice is still unmatched, and in that state the route is genuinely
    # unknown — AP assigns first, whoever matches decides the route later.
    v = await _make_vendor(admin_client, "VND-ASSIGN-ROUTE-PO")
    inv = await _make_invoice(admin_client, v["id"], number="ASSIGN-ROUTE-PO")
    assignee = await _make_user()

    r = await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match",
                                json={"user_id": str(assignee)})
    assert r.status_code == 200, r.text

    task = await _open_match_task(inv["id"])
    assert task.title == f"Match Invoice — {inv['internal_ref']}"  # ISS-0272
    assert "PO lines" in task.description


@pytest.mark.asyncio
async def test_assign_match_uses_agreement_wording_for_an_agreement_invoice(admin_client):
    from tests.test_agreements import AGR_URL, _agr_payload

    v = await _make_vendor(admin_client, "VND-ASSIGN-ROUTE-AGR")
    agr = (await admin_client.post(AGR_URL, json=_agr_payload(v["id"]))).json()
    inv = await _make_invoice(admin_client, v["id"], number="ASSIGN-ROUTE-AGR")
    assignee = await _make_user()

    # An invoice already linked to an agreement and knocked back to exception
    # — the state in which re-assignment actually happens on this route.
    import app.db.session as session_module
    from app.models.invoice import Invoice
    async with session_module.AsyncSessionLocal() as db:
        row = (await db.execute(select(Invoice).where(
            Invoice.id == uuid.UUID(inv["id"])))).scalar_one()
        row.agreement_id = uuid.UUID(agr["id"])
        row.status = "exception"
        await db.commit()

    r = await admin_client.post(f"{INV_URL}/{inv['id']}/assign-match",
                                json={"user_id": str(assignee)})
    assert r.status_code == 200, r.text

    task = await _open_match_task(inv["id"])
    assert task.title == f"Match Invoice — {inv['internal_ref']} — {agr['number']}"  # ISS-0272
    assert "PO" not in task.title
    assert "PO lines" not in task.description
    assert "supporting receipts" in task.description
