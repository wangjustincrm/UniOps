"""Dashboard counts that follow the Task Inbox / the PRD.

ISS-0387 point 3: the approver's Pending Approvals card counted the panel's rows
(at most 8). ISS-0401 point 6: Pending Invoices. Point 7: Approved Today."""
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import hash_password
from app.crud import dashboard as dash
from app.crud import task as task_crud
from app.models.agreement import PurchaseAgreement
from app.models.invoice import Invoice
from app.models.pa import PaymentApplication
from app.models.pr import PurchaseRequest
from app.models.task import Task
from app.models.user import User
from app.models.vendor import Vendor


def _kpi(resp, title):
    return next(k.value for k in resp.kpis if k.title == title)


def _user(role):
    uid = uuid.uuid4()
    return User(id=uid, email=f"u-{uid.hex[:10]}@example.com", hashed_password=hash_password("x"),
                full_name=f"U {uid.hex[:4]}", role=role, is_active=True)


def _task(doc_type, task_type, doc_id, user_id, role):
    return Task(id=uuid.uuid4(), type=task_type, priority="normal", document_type=doc_type,
                document_id=doc_id, document_number=f"N-{doc_id.hex[:6]}", assigned_role=role,
                assigned_user_id=user_id, title="Approve", is_completed=False)


async def _vendor(db):
    v = Vendor(id=uuid.uuid4(), code=f"V{uuid.uuid4().hex[:8]}", name="V", category="general",
               contact_name="c", contact_email="v@x.com", payment_terms="net30")
    db.add(v)
    await db.flush()
    return v


def _pa(vendor, user, status, approved_at=None):
    return PaymentApplication(id=uuid.uuid4(), pa_number=f"PA-{uuid.uuid4().hex[:10]}", title="t",
                              po_id=None, vendor_id=vendor.id, vendor_name="V",
                              subtotal=Decimal("10"), payment_amount=Decimal("10"),
                              status=status, created_by=user.id, approved_at=approved_at)


# A role of its own keeps pool tasks other tests leave in the shared DB out.
def _role():
    return f"b8_{uuid.uuid4().hex[:8]}"


async def test_pending_approvals_card_equals_the_task_inbox(test_engine):
    sf = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    role = _role()
    async with sf() as db:
        mgr = _user(role)
        other = _user(role)
        db.add_all([mgr, other])
        vendor = await _vendor(db)
        for _ in range(10):
            pr = PurchaseRequest(id=uuid.uuid4(), number=f"PR-{uuid.uuid4().hex[:10]}", title="t",
                                 type=2, status="in_review", created_by=other.id)
            db.add(pr)
            db.add(_task("pr", "approve_pr", pr.id, mgr.id, role))
        direct = _pa(vendor, other, "in_review")
        db.add(direct)
        db.add(_task("pa_dir", "approve_pa", direct.id, mgr.id, role))
        agr = PurchaseAgreement(id=uuid.uuid4(), number=f"AGR-{uuid.uuid4().hex[:10]}", title="t",
                                agreement_type="house_account", status="in_review",
                                vendor_id=vendor.id, vendor_name="V", created_by=other.id,
                                owner_id=other.id, valid_from=date(2026, 1, 1),
                                valid_to=date(2099, 12, 31))
        db.add(agr)
        db.add(_task("agr", "approve_agr", agr.id, mgr.id, role))
        # somebody else's work never counts
        foreign = PurchaseRequest(id=uuid.uuid4(), number=f"PR-{uuid.uuid4().hex[:10]}", title="t",
                                  type=2, status="in_review", created_by=other.id)
        db.add(foreign)
        db.add(_task("pr", "approve_pr", foreign.id, other.id, role))
        await db.commit()

        board = await dash.build_approver(db, mgr.id, role)
        inbox = [t for t in await task_crud.get_for_role(db, role, mgr.id)
                 if t.type.startswith("approve")]
        assert len(inbox) == 12
        assert _kpi(board, "Pending Approvals") == "12"
        assert len(board.pending_approvals) == 8   # the panel keeps its size


async def test_direct_pa_is_in_the_pending_panel(test_engine):
    sf = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    role = _role()
    async with sf() as db:
        mgr = _user(role)
        db.add(mgr)
        vendor = await _vendor(db)
        direct = _pa(vendor, mgr, "in_review")
        db.add(direct)
        db.add(_task("pa_dir", "approve_pa", direct.id, mgr.id, role))
        await db.commit()
        board = await dash.build_approver(db, mgr.id, role)
        assert [(a.doc_type, a.id) for a in board.pending_approvals] == [("PA", direct.id)]


async def test_approved_today_keeps_a_pa_paid_the_same_day(test_engine):
    sf = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with sf() as db:
        before = int(_kpi(await dash.build_finance_bp(db), "Approved Today"))
        me = _user("finance_bp")
        db.add(me)
        vendor = await _vendor(db)
        now = datetime.now(timezone.utc)
        pa = _pa(vendor, me, "approved", now)
        db.add(pa)
        await db.commit()
        assert int(_kpi(await dash.build_finance_bp(db), "Approved Today")) == before + 1
        pa.status = "processed"
        pa.paid_at = now
        await db.commit()
        assert int(_kpi(await dash.build_finance_bp(db), "Approved Today")) == before + 1


async def test_pending_invoices_are_the_ones_with_work_left(test_engine):
    sf = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with sf() as db:
        me = _user("finance_manager")
        db.add(me)
        vendor = await _vendor(db)
        before = int(_kpi(await dash.build_finance_manager(db, me.id, me.role), "Pending Invoices"))
        for st in ("unmatched", "match_review", "exception", "matched", "partially_paid", "paid"):
            db.add(Invoice(id=uuid.uuid4(), internal_ref=f"INV-{uuid.uuid4().hex[:10]}",
                           vendor_invoice_number=f"VI-{uuid.uuid4().hex[:10]}",
                           invoice_date=date(2026, 12, 1), due_date=date(2026, 12, 31),
                           vendor_id=vendor.id, vendor_name="V", amount=Decimal("10"),
                           total_amount=Decimal("10"), currency="CAD", status=st,
                           uploaded_by=me.id))
        await db.commit()
        after = int(_kpi(await dash.build_finance_manager(db, me.id, me.role), "Pending Invoices"))
        assert after == before + 3
