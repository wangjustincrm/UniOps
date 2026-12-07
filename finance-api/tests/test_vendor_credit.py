"""Vendor Credit — Phase A (record + review, no money movement)."""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient
from jose import jwt
from sqlalchemy.exc import IntegrityError

from app.core.plant_time import plant_now, plant_today
from app.core.config import settings
from app.db.base import get_db
from app.main import app


def _row(**overrides):
    """A minimal valid vendor_credits row. Callers override just the columns
    relevant to the constraint under test; every NOT-NULL column without a
    Column-level default is filled in here so a Core insert() can be issued
    directly against VendorCredit.__table__ without going through the ORM's
    add()/flush() machinery."""
    base = dict(
        credit_number=f"VC-{uuid.uuid4().hex[:12]}",
        vendor_id=uuid.uuid4(),
        vendor_name="Test Vendor",
        vendor_credit_number=f"VCN-{uuid.uuid4().hex[:8]}",
        credit_date=date(2026, 8, 1),
        amount=Decimal("100.00"),
        tax_amount=Decimal("0.00"),
        total_amount=Decimal("100.00"),
        applied_amount=Decimal("0.00"),
        remaining_amount=Decimal("100.00"),
        uploaded_by=uuid.uuid4(),
        uploaded_at=datetime.now(timezone.utc),
    )
    base.update(overrides)
    return base


def test_vendor_credit_model_mapped():
    from app.models.vendor_credit import VendorCredit
    cols = {c.name for c in VendorCredit.__table__.columns}
    assert {"credit_number", "vendor_id", "vendor_name", "vendor_credit_number",
            "credit_date", "currency", "amount", "tax_amount", "total_amount",
            "applied_amount", "remaining_amount", "status",
            "po_id", "po_number", "line_items", "file_name", "notes",
            "source", "source_ref", "opening_balance",
            "imported_from_sync_run_id",
            "uploaded_by", "uploaded_by_name", "uploaded_at",
            "reviewed_by", "reviewed_by_name", "reviewed_at",
            "review_note"} <= cols
    assert VendorCredit.__tablename__ == "vendor_credits"


def test_vendor_credit_status_constants():
    from app.models.vendor_credit import AVAILABLE, EXHAUSTED, PENDING_REVIEW, VOID
    assert (PENDING_REVIEW, AVAILABLE, EXHAUSTED, VOID) == (
        "pending_review", "available", "exhausted", "void")


@pytest.mark.anyio
async def test_migration_creates_table_with_checks(db_session):
    cols = (await db_session.execute(sa.text(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'vendor_credits'"
    ))).scalars().all()
    assert {"credit_number", "total_amount", "remaining_amount", "source"} <= set(cols)

    checks = (await db_session.execute(sa.text(
        "SELECT conname FROM pg_constraint WHERE conrelid = 'vendor_credits'::regclass "
        "AND contype = 'c'"
    ))).scalars().all()
    assert "ck_vendor_credits_total_positive" in checks
    assert "ck_vendor_credits_balance" in checks
    assert "ck_vendor_credits_nonneg" in checks

    idx = (await db_session.execute(sa.text(
        "SELECT indexname FROM pg_indexes WHERE tablename = 'vendor_credits'"
    ))).scalars().all()
    assert "uq_vendor_credits_vendor_docno" in idx
    assert "uq_vendor_credits_source_ref" in idx
    assert "ix_vendor_credits_available" in idx


@pytest.mark.anyio
async def test_check_total_positive_rejects_zero_and_negative(db_session):
    """ck_vendor_credits_total_positive: total_amount must be > 0.

    The zero case is set up so applied_amount + remaining_amount = 0 = total,
    which satisfies ck_vendor_credits_balance and ck_vendor_credits_nonneg —
    isolating the failure to ck_vendor_credits_total_positive alone.
    """
    from app.models.vendor_credit import VendorCredit

    with pytest.raises(IntegrityError) as exc:
        await db_session.execute(sa.insert(VendorCredit).values(
            **_row(total_amount=Decimal("0.00"), applied_amount=Decimal("0.00"),
                   remaining_amount=Decimal("0.00"))))
    assert "ck_vendor_credits_total_positive" in str(exc.value)
    await db_session.rollback()

    # A negative total_amount is rejected too. It necessarily also breaks
    # ck_vendor_credits_nonneg or ck_vendor_credits_balance (nonneg
    # applied/remaining can never sum to a negative total), so only the
    # error type is asserted here — not which constraint fires first.
    with pytest.raises(IntegrityError):
        await db_session.execute(sa.insert(VendorCredit).values(
            **_row(total_amount=Decimal("-5.00"), applied_amount=Decimal("0.00"),
                   remaining_amount=Decimal("-5.00"))))
    await db_session.rollback()


@pytest.mark.anyio
async def test_check_balance_rejects_mismatch(db_session):
    """ck_vendor_credits_balance: applied_amount + remaining_amount must equal
    total_amount. 50 + 40 != 100, with every other constraint satisfied."""
    from app.models.vendor_credit import VendorCredit

    with pytest.raises(IntegrityError) as exc:
        await db_session.execute(sa.insert(VendorCredit).values(
            **_row(total_amount=Decimal("100.00"), applied_amount=Decimal("50.00"),
                   remaining_amount=Decimal("40.00"))))
    assert "ck_vendor_credits_balance" in str(exc.value)
    await db_session.rollback()


@pytest.mark.anyio
async def test_check_nonneg_rejects_negative_applied(db_session):
    """ck_vendor_credits_nonneg: applied_amount must be >= 0. remaining_amount
    is set to keep the balance constraint satisfied (-10 + 110 = 100), so only
    ck_vendor_credits_nonneg is broken."""
    from app.models.vendor_credit import VendorCredit

    with pytest.raises(IntegrityError) as exc:
        await db_session.execute(sa.insert(VendorCredit).values(
            **_row(total_amount=Decimal("100.00"), applied_amount=Decimal("-10.00"),
                   remaining_amount=Decimal("110.00"))))
    assert "ck_vendor_credits_nonneg" in str(exc.value)
    await db_session.rollback()


@pytest.mark.anyio
async def test_unique_vendor_docno_blocks_duplicate_upload(db_session):
    """uq_vendor_credits_vendor_docno: two non-void 'upload' rows for the same
    (vendor_id, vendor_credit_number) must collide."""
    from app.models.vendor_credit import PENDING_REVIEW, SOURCE_UPLOAD, VendorCredit

    vendor_id = uuid.uuid4()
    docno = f"VCN-{uuid.uuid4().hex[:8]}"
    await db_session.execute(sa.insert(VendorCredit).values(
        **_row(vendor_id=vendor_id, vendor_credit_number=docno,
               source=SOURCE_UPLOAD, status=PENDING_REVIEW)))

    with pytest.raises(IntegrityError) as exc:
        await db_session.execute(sa.insert(VendorCredit).values(
            **_row(vendor_id=vendor_id, vendor_credit_number=docno,
                   source=SOURCE_UPLOAD, status=PENDING_REVIEW)))
    assert "uq_vendor_credits_vendor_docno" in str(exc.value)
    await db_session.rollback()


@pytest.mark.anyio
async def test_unique_vendor_docno_allows_reupload_after_void(db_session):
    """The re-upload-after-rejection rule: if the first row for a
    (vendor_id, vendor_credit_number) is void, a second row with the same
    pair MUST succeed — the partial unique index only guards non-void rows."""
    from app.models.vendor_credit import PENDING_REVIEW, SOURCE_UPLOAD, VOID, VendorCredit

    vendor_id = uuid.uuid4()
    docno = f"VCN-{uuid.uuid4().hex[:8]}"
    await db_session.execute(sa.insert(VendorCredit).values(
        **_row(vendor_id=vendor_id, vendor_credit_number=docno,
               source=SOURCE_UPLOAD, status=VOID)))

    # Must not raise.
    await db_session.execute(sa.insert(VendorCredit).values(
        **_row(vendor_id=vendor_id, vendor_credit_number=docno,
               source=SOURCE_UPLOAD, status=PENDING_REVIEW)))


@pytest.mark.anyio
async def test_unique_vendor_docno_spans_sources(db_session):
    """uq_vendor_credits_vendor_docno is NOT scoped by `source`.

    A credit note AP uploads manually and the same vendor document pulled in
    later by the Phase C QBO import are one document, not two. If the index
    were scoped to source = 'upload', both rows would live and the vendor's
    available credit pool would silently double — with each row looking
    legitimate on its own, so drift detection could not see it.
    """
    from app.models.vendor_credit import (
        PENDING_REVIEW, SOURCE_QBO_IMPORT, SOURCE_UPLOAD, VendorCredit,
    )

    vendor_id = uuid.uuid4()
    docno = f"VCN-{uuid.uuid4().hex[:8]}"
    await db_session.execute(sa.insert(VendorCredit).values(
        **_row(vendor_id=vendor_id, vendor_credit_number=docno,
               source=SOURCE_UPLOAD, status=PENDING_REVIEW)))

    with pytest.raises(IntegrityError) as exc:
        await db_session.execute(sa.insert(VendorCredit).values(
            **_row(vendor_id=vendor_id, vendor_credit_number=docno,
                   source=SOURCE_QBO_IMPORT, status=PENDING_REVIEW)))
    assert "uq_vendor_credits_vendor_docno" in str(exc.value)
    await db_session.rollback()


@pytest.mark.anyio
async def test_unique_vendor_docno_void_carve_out_survives_across_sources(db_session):
    """Widening the predicate to every source must not cost the void carve-out:
    a voided row still lets the same vendor document be recorded again, even
    when the second row arrives from a different source."""
    from app.models.vendor_credit import (
        PENDING_REVIEW, SOURCE_QBO_IMPORT, SOURCE_UPLOAD, VOID, VendorCredit,
    )

    vendor_id = uuid.uuid4()
    docno = f"VCN-{uuid.uuid4().hex[:8]}"
    await db_session.execute(sa.insert(VendorCredit).values(
        **_row(vendor_id=vendor_id, vendor_credit_number=docno,
               source=SOURCE_UPLOAD, status=VOID)))

    # Must not raise.
    await db_session.execute(sa.insert(VendorCredit).values(
        **_row(vendor_id=vendor_id, vendor_credit_number=docno,
               source=SOURCE_QBO_IMPORT, status=PENDING_REVIEW)))


@pytest.mark.anyio
async def test_create_rejects_document_already_present_from_another_source(db_session):
    """crud._find_duplicate must match the index it fast-paths: a QBO-imported
    row for the same (vendor, document number) makes a manual upload a
    DuplicateCredit (409), not a raw IntegrityError surfacing as a 500."""
    from app.crud import vendor_credit as crud
    from app.models.vendor_credit import (
        PENDING_REVIEW, SOURCE_QBO_IMPORT, VendorCredit,
    )

    vid = uuid.uuid4()
    docno = "11DJ-MFHX-N4JG"      # the number _create_payload() uses
    await db_session.execute(sa.insert(VendorCredit).values(
        **_row(vendor_id=vid, vendor_credit_number=docno,
               source=SOURCE_QBO_IMPORT, status=PENDING_REVIEW)))
    await db_session.commit()

    with pytest.raises(crud.DuplicateCredit):
        await crud.create(db_session, payload=_create_payload(vendor_id=vid),
                          uploaded_by=uuid.uuid4(), uploaded_by_name="AP")


@pytest.mark.anyio
async def test_unique_source_ref_blocks_duplicate_but_allows_null(db_session):
    """uq_vendor_credits_source_ref: two rows sharing (source, source_ref)
    collide when source_ref is set, but rows with source_ref IS NULL never
    collide with each other (the partial index excludes NULLs)."""
    from app.models.vendor_credit import SOURCE_QBO_IMPORT, VendorCredit

    ref = f"REF-{uuid.uuid4().hex[:8]}"
    await db_session.execute(sa.insert(VendorCredit).values(
        **_row(source=SOURCE_QBO_IMPORT, source_ref=ref)))

    with pytest.raises(IntegrityError) as exc:
        await db_session.execute(sa.insert(VendorCredit).values(
            **_row(source=SOURCE_QBO_IMPORT, source_ref=ref)))
    assert "uq_vendor_credits_source_ref" in str(exc.value)
    await db_session.rollback()

    # Two NULL source_ref rows must NOT collide.
    await db_session.execute(sa.insert(VendorCredit).values(
        **_row(source=SOURCE_QBO_IMPORT, source_ref=None)))
    await db_session.execute(sa.insert(VendorCredit).values(
        **_row(source=SOURCE_QBO_IMPORT, source_ref=None)))


def _create_payload(**over):
    from app.schemas.vendor_credit import VendorCreditCreate
    p = dict(
        vendor_id=uuid.uuid4(), vendor_name="Amazon Business",
        vendor_credit_number="11DJ-MFHX-N4JG",
        credit_date=date(2026, 7, 1), currency="CAD",
        amount=Decimal("-0.04"), tax_amount=Decimal("0"),
        po_id=None, po_number="PO-089-2605-23",
        line_items=[{"description": "Export Fee", "quantity": 1,
                     "unit_price": -0.04, "line_total": -0.04}],
        file_name="AmazonBusiness_CreditNote_11DJ-MFHX-N4JG.pdf", notes=None,
    )
    p.update(over)
    return VendorCreditCreate(**p)


@pytest.mark.anyio
async def test_create_stores_negative_input_as_positive(db_session):
    from app.crud import vendor_credit as crud
    uid = uuid.uuid4()
    vc = await crud.create(db_session, payload=_create_payload(),
                           uploaded_by=uid, uploaded_by_name="AP Clerk")
    await db_session.commit()
    assert vc.amount == Decimal("0.04")
    assert vc.tax_amount == Decimal("0.00")
    assert vc.total_amount == Decimal("0.04")
    assert vc.remaining_amount == Decimal("0.04")
    assert vc.applied_amount == Decimal("0.00")
    assert vc.status == "pending_review"
    assert vc.source == "upload"
    assert vc.opening_balance is False
    assert vc.credit_number.startswith("VC-")
    assert vc.po_number == "PO-089-2605-23"


@pytest.mark.anyio
async def test_create_normalises_negative_tax_too(db_session):
    from app.crud import vendor_credit as crud
    vc = await crud.create(
        db_session,
        payload=_create_payload(amount=Decimal("-100.00"), tax_amount=Decimal("-13.00")),
        uploaded_by=uuid.uuid4(), uploaded_by_name="AP Clerk")
    await db_session.commit()
    assert vc.amount == Decimal("100.00")
    assert vc.tax_amount == Decimal("13.00")
    assert vc.total_amount == Decimal("113.00")


@pytest.mark.anyio
async def test_create_rejects_zero_total(db_session):
    from app.crud import vendor_credit as crud
    with pytest.raises(ValueError, match="must not be zero"):
        await crud.create(
            db_session,
            payload=_create_payload(amount=Decimal("0"), tax_amount=Decimal("0")),
            uploaded_by=uuid.uuid4(), uploaded_by_name="AP Clerk")


@pytest.mark.anyio
async def test_create_allocates_sequential_numbers(db_session):
    from app.crud import vendor_credit as crud
    vid = uuid.uuid4()
    a = await crud.create(db_session, payload=_create_payload(vendor_id=vid, vendor_credit_number="CN-1"),
                          uploaded_by=uuid.uuid4(), uploaded_by_name="AP")
    b = await crud.create(db_session, payload=_create_payload(vendor_id=vid, vendor_credit_number="CN-2"),
                          uploaded_by=uuid.uuid4(), uploaded_by_name="AP")
    await db_session.commit()
    prefix = f"VC-{plant_today():%Y%m%d}-"
    assert a.credit_number == f"{prefix}0001"
    assert b.credit_number == f"{prefix}0002"


@pytest.mark.anyio
async def test_create_rejects_same_vendor_same_document_number(db_session):
    from app.crud import vendor_credit as crud
    vid = uuid.uuid4()
    first = await crud.create(db_session, payload=_create_payload(vendor_id=vid),
                              uploaded_by=uuid.uuid4(), uploaded_by_name="AP")
    await db_session.commit()
    with pytest.raises(crud.DuplicateCredit) as exc:
        await crud.create(db_session, payload=_create_payload(vendor_id=vid),
                          uploaded_by=uuid.uuid4(), uploaded_by_name="AP")
    assert exc.value.existing.id == first.id


@pytest.mark.anyio
async def test_same_document_number_allowed_for_a_different_vendor(db_session):
    from app.crud import vendor_credit as crud
    await crud.create(db_session, payload=_create_payload(vendor_id=uuid.uuid4()),
                      uploaded_by=uuid.uuid4(), uploaded_by_name="AP")
    await crud.create(db_session, payload=_create_payload(vendor_id=uuid.uuid4()),
                      uploaded_by=uuid.uuid4(), uploaded_by_name="AP")
    await db_session.commit()


@pytest.mark.anyio
async def test_create_converts_racing_duplicate_to_duplicate_credit(db_session, monkeypatch):
    """_find_duplicate is check-then-act: a concurrent create() can commit its
    row between our SELECT and our flush. True concurrency is awkward to
    force in a single session, so this simulates the miss directly: the fast
    -path SELECT is stubbed to report "no duplicate" exactly once (as it
    would if the race window closed the wrong way), while the real duplicate
    row already exists and is committed. create() must still convert the
    resulting IntegrityError from uq_vendor_credits_vendor_docno into
    DuplicateCredit — never let it leak — because callers only handle
    DuplicateCredit and would otherwise surface a 500 instead of a 409.
    """
    from app.crud import vendor_credit as crud

    vid = uuid.uuid4()
    first = await crud.create(db_session, payload=_create_payload(vendor_id=vid),
                              uploaded_by=uuid.uuid4(), uploaded_by_name="AP")
    await db_session.commit()

    real_find_duplicate = crud._find_duplicate
    calls = {"n": 0}

    async def _find_duplicate_misses_once(db, vendor_id, doc_number):
        calls["n"] += 1
        if calls["n"] == 1:
            return None
        return await real_find_duplicate(db, vendor_id, doc_number)

    monkeypatch.setattr(crud, "_find_duplicate", _find_duplicate_misses_once)

    with pytest.raises(crud.DuplicateCredit) as exc:
        await crud.create(db_session, payload=_create_payload(vendor_id=vid),
                          uploaded_by=uuid.uuid4(), uploaded_by_name="AP")
    assert exc.value.existing.id == first.id
    assert calls["n"] == 2  # fast-path miss, then the post-IntegrityError re-query


@pytest_asyncio.fixture
async def pending_credit(db_session):
    from app.crud import vendor_credit as crud
    vc = await crud.create(db_session, payload=_create_payload(),
                           uploaded_by=uuid.uuid4(), uploaded_by_name="AP")
    await db_session.commit()
    return vc


@pytest.mark.anyio
async def test_approve_makes_it_available(db_session, pending_credit):
    from app.crud import vendor_credit as crud
    reviewer = uuid.uuid4()
    vc = await crud.approve(db_session, pending_credit, reviewed_by=reviewer,
                            reviewed_by_name="Finance Manager", note=None)
    await db_session.commit()
    assert vc.status == "available"
    assert vc.reviewed_by == reviewer
    assert vc.reviewed_at is not None


@pytest.mark.anyio
async def test_crud_approve_checks_status_only(db_session):
    """crud.approve only enforces the status transition. Who may approve is
    the API route's job: since ISS-0239 the recorder may not (System Admin
    excepted) — see test_recorder_cannot_approve_own_credit below."""
    from app.crud import vendor_credit as crud
    me = uuid.uuid4()
    vc = await crud.create(db_session, payload=_create_payload(),
                           uploaded_by=me, uploaded_by_name="AP")
    await db_session.commit()
    vc = await crud.approve(db_session, vc, reviewed_by=me,
                            reviewed_by_name="AP", note=None)
    await db_session.commit()
    assert vc.status == "available"


@pytest.mark.anyio
async def test_reject_voids_with_a_note(db_session, pending_credit):
    from app.crud import vendor_credit as crud
    vc = await crud.reject(db_session, pending_credit, reviewed_by=uuid.uuid4(),
                           reviewed_by_name="FM", note="Duplicate of CN-9")
    await db_session.commit()
    assert vc.status == "void"
    assert vc.review_note == "Duplicate of CN-9"


@pytest.mark.anyio
async def test_cannot_approve_twice(db_session, pending_credit):
    from app.crud import vendor_credit as crud
    await crud.approve(db_session, pending_credit, reviewed_by=uuid.uuid4(),
                       reviewed_by_name="FM", note=None)
    await db_session.commit()
    with pytest.raises(crud.InvalidTransition):
        await crud.approve(db_session, pending_credit, reviewed_by=uuid.uuid4(),
                           reviewed_by_name="FM", note=None)


@pytest.mark.anyio
async def test_void_requires_available_and_untouched(db_session, pending_credit):
    from app.crud import vendor_credit as crud
    # Not yet available → refuse.
    with pytest.raises(crud.InvalidTransition):
        await crud.void(db_session, pending_credit, reviewed_by=uuid.uuid4(),
                        reviewed_by_name="FM", note="oops")

    await crud.approve(db_session, pending_credit, reviewed_by=uuid.uuid4(),
                       reviewed_by_name="FM", note=None)
    await db_session.commit()

    # Simulate a Phase-B application having consumed part of it.
    pending_credit.applied_amount = Decimal("0.02")
    pending_credit.remaining_amount = Decimal("0.02")
    await db_session.flush()
    with pytest.raises(crud.InvalidTransition, match="already been applied"):
        await crud.void(db_session, pending_credit, reviewed_by=uuid.uuid4(),
                        reviewed_by_name="FM", note="oops")


@pytest.mark.anyio
async def test_rejected_document_number_can_be_re_uploaded(db_session, pending_credit):
    """The partial unique index excludes voided rows, so a corrected
    re-upload of the same vendor document number must succeed."""
    from app.crud import vendor_credit as crud
    await crud.reject(db_session, pending_credit, reviewed_by=uuid.uuid4(),
                      reviewed_by_name="FM", note="wrong amount")
    await db_session.commit()
    again = await crud.create(
        db_session,
        payload=_create_payload(vendor_id=pending_credit.vendor_id),
        uploaded_by=uuid.uuid4(), uploaded_by_name="AP")
    await db_session.commit()
    assert again.status == "pending_review"


def _h(role="ap_clerk", sub=None):
    token = jwt.encode({"type": "access", "sub": str(sub or uuid.uuid4()), "role": role,
                        "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
                       settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def client(db_session):
    async def _override_get_db():
        yield db_session
    app.dependency_overrides[get_db] = _override_get_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


def _api_body(**over):
    b = dict(
        vendor_id=str(uuid.uuid4()), vendor_name="Amazon Business",
        vendor_credit_number="11DJ-MFHX-N4JG", credit_date="2026-07-01",
        currency="CAD", amount="-0.04", tax_amount="0",
        po_number="PO-089-2605-23", line_items=[], file_name="cn.pdf",
    )
    b.update(over)
    return b


@pytest.mark.anyio
async def test_post_creates_pending_credit_with_positive_amount(client):
    r = await client.post("/finance/v1/vendor-credits", json=_api_body(), headers=_h())
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "pending_review"
    assert body["total_amount"] == "0.04"
    assert body["credit_number"].startswith("VC-")


@pytest.mark.anyio
async def test_post_requires_a_token(client):
    r = await client.post("/finance/v1/vendor-credits", json=_api_body())
    assert r.status_code == 403


@pytest.mark.anyio
async def test_post_duplicate_returns_409_with_existing_number(client):
    vid = str(uuid.uuid4())
    first = await client.post("/finance/v1/vendor-credits",
                              json=_api_body(vendor_id=vid), headers=_h())
    assert first.status_code == 201
    dup = await client.post("/finance/v1/vendor-credits",
                            json=_api_body(vendor_id=vid), headers=_h())
    assert dup.status_code == 409
    assert first.json()["credit_number"] in dup.json()["detail"]


@pytest.mark.anyio
async def test_list_filters_by_status(client):
    await client.post("/finance/v1/vendor-credits", json=_api_body(), headers=_h())
    r = await client.get("/finance/v1/vendor-credits",
                         params={"status": "pending_review"}, headers=_h())
    assert r.status_code == 200
    assert r.json()["total"] >= 1
    assert all(i["status"] == "pending_review" for i in r.json()["items"])

    empty = await client.get("/finance/v1/vendor-credits",
                             params={"status": "available"}, headers=_h())
    assert empty.json()["total"] == 0


@pytest.mark.anyio
async def test_approve_flips_to_available(client):
    created = (await client.post("/finance/v1/vendor-credits",
                                 json=_api_body(), headers=_h())).json()
    r = await client.post(f"/finance/v1/vendor-credits/{created['id']}/approve",
                          json={}, headers=_h("system_admin"))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "available"


@pytest.mark.anyio
async def test_approving_twice_returns_409(client):
    created = (await client.post("/finance/v1/vendor-credits",
                                 json=_api_body(), headers=_h())).json()
    await client.post(f"/finance/v1/vendor-credits/{created['id']}/approve",
                      json={}, headers=_h("system_admin"))
    again = await client.post(f"/finance/v1/vendor-credits/{created['id']}/approve",
                              json={}, headers=_h("system_admin"))
    assert again.status_code == 409


@pytest.mark.anyio
async def test_reject_requires_a_note(client):
    created = (await client.post("/finance/v1/vendor-credits",
                                 json=_api_body(), headers=_h())).json()
    r = await client.post(f"/finance/v1/vendor-credits/{created['id']}/reject",
                          json={"note": ""}, headers=_h("system_admin"))
    assert r.status_code == 422


@pytest.mark.anyio
async def test_detail_404_for_unknown_id(client):
    r = await client.get(f"/finance/v1/vendor-credits/{uuid.uuid4()}", headers=_h())
    assert r.status_code == 404


@pytest.mark.anyio
async def test_approve_denies_role_without_the_manage_permission(client):
    """The conftest test schema seeds role_permissions with only
    finance.coa.manage / finance.period.close / finance.jv.post — ap_clerk has
    no grant for epms.vendor_credit.manage, so require_permission must deny
    it with 403 rather than admitting by construction (system_admin always
    short-circuits the gate and would never exercise this path)."""
    created = (await client.post("/finance/v1/vendor-credits",
                                 json=_api_body(), headers=_h())).json()
    r = await client.post(f"/finance/v1/vendor-credits/{created['id']}/approve",
                          json={}, headers=_h("ap_clerk"))
    assert r.status_code == 403


@pytest.mark.anyio
async def test_approve_allows_non_admin_role_granted_the_permission(client, db_session):
    """Proves the gate admits on an actual role_permissions grant, not just on
    the system_admin shortcut — mirrors how tests/conftest.py seeds its own
    phase-2 permission rows."""
    await db_session.execute(sa.text(
        "INSERT INTO permission_defs (key, module, label, sort) "
        "VALUES ('epms.vendor_credit.manage', 'epms', 'epms.vendor_credit.manage', 0) "
        "ON CONFLICT (key) DO NOTHING"))
    await db_session.execute(sa.text(
        "INSERT INTO role_permissions (role_code, permission_key) "
        "VALUES ('ap_clerk', 'epms.vendor_credit.manage')"))
    await db_session.commit()

    created = (await client.post("/finance/v1/vendor-credits",
                                 json=_api_body(), headers=_h())).json()
    r = await client.post(f"/finance/v1/vendor-credits/{created['id']}/approve",
                          json={}, headers=_h("ap_clerk"))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "available"


async def _grant_manage_to_ap_clerk(db_session):
    await db_session.execute(sa.text(
        "INSERT INTO permission_defs (key, module, label, sort) "
        "VALUES ('epms.vendor_credit.manage', 'epms', 'epms.vendor_credit.manage', 0) "
        "ON CONFLICT (key) DO NOTHING"))
    await db_session.execute(sa.text(
        "INSERT INTO role_permissions (role_code, permission_key) "
        "VALUES ('ap_clerk', 'epms.vendor_credit.manage') ON CONFLICT DO NOTHING"))
    await db_session.commit()


@pytest.mark.anyio
async def test_recorder_cannot_approve_own_credit(client, db_session):
    """ISS-0239: the person who recorded a credit cannot approve it, even with
    Manage Vendor Credits; the credit stays pending_review."""
    await _grant_manage_to_ap_clerk(db_session)
    me = uuid.uuid4()
    created = (await client.post("/finance/v1/vendor-credits",
                                 json=_api_body(), headers=_h("ap_clerk", sub=me))).json()
    r = await client.post(f"/finance/v1/vendor-credits/{created['id']}/approve",
                          json={}, headers=_h("ap_clerk", sub=me))
    assert r.status_code == 403, r.text
    assert "another person" in r.json()["detail"]
    detail = await client.get(f"/finance/v1/vendor-credits/{created['id']}", headers=_h())
    assert detail.json()["status"] == "pending_review"


@pytest.mark.anyio
async def test_another_holder_approves_after_recorder_is_refused(client, db_session):
    await _grant_manage_to_ap_clerk(db_session)
    me = uuid.uuid4()
    created = (await client.post("/finance/v1/vendor-credits",
                                 json=_api_body(), headers=_h("ap_clerk", sub=me))).json()
    r = await client.post(f"/finance/v1/vendor-credits/{created['id']}/approve",
                          json={}, headers=_h("ap_clerk"))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "available"


@pytest.mark.anyio
async def test_system_admin_may_approve_own_credit(client):
    me = uuid.uuid4()
    created = (await client.post("/finance/v1/vendor-credits",
                                 json=_api_body(), headers=_h("system_admin", sub=me))).json()
    r = await client.post(f"/finance/v1/vendor-credits/{created['id']}/approve",
                          json={}, headers=_h("system_admin", sub=me))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "available"


@pytest.mark.anyio
async def test_recorder_may_still_reject_own_credit(client, db_session):
    """Only Approve is limited; Reject is not (Cassie, 2026-12-04)."""
    await _grant_manage_to_ap_clerk(db_session)
    me = uuid.uuid4()
    created = (await client.post("/finance/v1/vendor-credits",
                                 json=_api_body(), headers=_h("ap_clerk", sub=me))).json()
    r = await client.post(f"/finance/v1/vendor-credits/{created['id']}/reject",
                          json={"note": "Entered twice"}, headers=_h("ap_clerk", sub=me))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "void"


@pytest.mark.anyio
async def test_void_success_flips_available_to_void(client):
    created = (await client.post("/finance/v1/vendor-credits",
                                 json=_api_body(), headers=_h())).json()
    await client.post(f"/finance/v1/vendor-credits/{created['id']}/approve",
                      json={}, headers=_h("system_admin"))
    r = await client.post(f"/finance/v1/vendor-credits/{created['id']}/void",
                          json={"note": "no longer needed"}, headers=_h("system_admin"))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "void"


@pytest.mark.anyio
async def test_void_pending_review_returns_409(client):
    created = (await client.post("/finance/v1/vendor-credits",
                                 json=_api_body(), headers=_h())).json()
    r = await client.post(f"/finance/v1/vendor-credits/{created['id']}/void",
                          json={"note": "no longer needed"}, headers=_h("system_admin"))
    assert r.status_code == 409


@pytest.mark.anyio
async def test_reject_success_flips_to_void_with_persisted_note(client):
    created = (await client.post("/finance/v1/vendor-credits",
                                 json=_api_body(), headers=_h())).json()
    r = await client.post(f"/finance/v1/vendor-credits/{created['id']}/reject",
                          json={"note": "wrong vendor"}, headers=_h("system_admin"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "void"
    assert body["review_note"] == "wrong vendor"


@pytest.mark.anyio
async def test_get_for_update_returns_the_row_under_a_lock(db_session, pending_credit):
    """FOR UPDATE has to be valid SQL against this table (no outer join, no
    aggregate) and still return the row — otherwise the review routes would
    500 rather than lock."""
    from app.crud import vendor_credit as crud
    locked = await crud.get_for_update(db_session, pending_credit.id)
    assert locked is not None and locked.id == pending_credit.id

    stmt = str(sa.select(type(locked)).where(
        type(locked).id == pending_credit.id).with_for_update())
    assert "FOR UPDATE" in stmt


@pytest.mark.anyio
async def test_review_routes_lock_the_row_and_reads_do_not(client, monkeypatch):
    """approve/reject/void guard on status and applied_amount check-then-act, so
    they must load the row FOR UPDATE; a concurrent Phase B application would
    otherwise be lost-updated (no CHECK constraint catches a void, which moves
    no monetary column). The read routes must NOT take that lock."""
    from app.crud import vendor_credit as crud

    real = crud.get_for_update
    calls = {"n": 0}

    async def spy(db, credit_id):
        calls["n"] += 1
        return await real(db, credit_id)

    monkeypatch.setattr(crud, "get_for_update", spy)

    created = (await client.post("/finance/v1/vendor-credits",
                                 json=_api_body(), headers=_h())).json()

    # Read path: unlocked.
    await client.get(f"/finance/v1/vendor-credits/{created['id']}", headers=_h())
    assert calls["n"] == 0

    # Each mutating route locks exactly once.
    await client.post(f"/finance/v1/vendor-credits/{created['id']}/approve",
                      json={}, headers=_h("system_admin"))
    assert calls["n"] == 1
    await client.post(f"/finance/v1/vendor-credits/{created['id']}/void",
                      json={"note": "no longer needed"}, headers=_h("system_admin"))
    assert calls["n"] == 2
    await client.post(f"/finance/v1/vendor-credits/{created['id']}/reject",
                      json={"note": "already void"}, headers=_h("system_admin"))
    assert calls["n"] == 3


@pytest.mark.anyio
async def test_list_rejects_zero_and_negative_limit(client):
    r = await client.get("/finance/v1/vendor-credits", params={"limit": 0}, headers=_h())
    assert r.status_code == 422

    r = await client.get("/finance/v1/vendor-credits", params={"limit": -1}, headers=_h())
    assert r.status_code == 422


# ── Manual credits (vendor will not issue a credit note) ─────────────────────

@pytest.mark.anyio
async def test_post_manual_credit_records_its_source(client):
    r = await client.post(
        "/finance/v1/vendor-credits",
        json=_api_body(vendor_credit_number="8480321003REV", amount="-2216.15",
                       file_name="MSC email.msg", source="manual",
                       notes="Duplicate payment; Hema Nanjiani (MSC) email 2026-09-25"),
        headers=_h())
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["source"] == "manual"
    # Same review gate and sign rule as an uploaded credit note.
    assert body["status"] == "pending_review"
    assert body["total_amount"] == "2216.15"


@pytest.mark.anyio
async def test_post_without_source_is_still_an_upload(client):
    r = await client.post("/finance/v1/vendor-credits", json=_api_body(), headers=_h())
    assert r.json()["source"] == "upload"


@pytest.mark.anyio
@pytest.mark.parametrize("notes", [None, "", "   "])
async def test_post_manual_credit_requires_notes(client, notes):
    r = await client.post("/finance/v1/vendor-credits",
                          json=_api_body(source="manual", notes=notes), headers=_h())
    assert r.status_code == 422
    assert "notes" in r.text


@pytest.mark.anyio
async def test_post_cannot_claim_the_qbo_import_source(client):
    # qbo_import rows skip review; only the Phase C import route may write one.
    r = await client.post("/finance/v1/vendor-credits",
                          json=_api_body(source="qbo_import", notes="x"), headers=_h())
    assert r.status_code == 422


@pytest.mark.anyio
async def test_manual_credit_collides_with_an_uploaded_one_of_the_same_number(client):
    # If the vendor later does issue the document, it must not double the credit.
    vid = str(uuid.uuid4())
    first = await client.post(
        "/finance/v1/vendor-credits",
        json=_api_body(vendor_id=vid, source="manual", notes="per email"), headers=_h())
    assert first.status_code == 201
    dup = await client.post("/finance/v1/vendor-credits",
                            json=_api_body(vendor_id=vid), headers=_h())
    assert dup.status_code == 409


# ── ISS-0089: "Recorded by" / "Reviewed by" show the person's name ──────────
# The access token carries only sub + role, so a name taken from the token was
# always None and the drawer showed "—". PRD UI-USER-001.

async def _seed_user(db_session, full_name):
    from app.models.mirrors import User
    uid = uuid.uuid4()
    db_session.add(User(id=uid, email=f"{uid.hex[:8]}@test.local", full_name=full_name))
    await db_session.flush()
    return uid


@pytest.mark.anyio
async def test_recorder_and_reviewer_are_named(client, db_session):
    recorder = await _seed_user(db_session, "Rita Recorder")
    reviewer = await _seed_user(db_session, "Victor Reviewer")

    created = await client.post("/finance/v1/vendor-credits",
                                json=_api_body(source="manual", notes="per vendor email"),
                                headers=_h(sub=recorder))
    assert created.status_code == 201, created.text
    assert created.json()["uploaded_by_name"] == "Rita Recorder"
    cid = created.json()["id"]

    approved = await client.post(f"/finance/v1/vendor-credits/{cid}/approve",
                                 json={}, headers=_h("system_admin", sub=reviewer))
    assert approved.status_code == 200, approved.text
    assert approved.json()["reviewed_by_name"] == "Victor Reviewer"

    voided = await client.post(f"/finance/v1/vendor-credits/{cid}/void",
                               json={"note": "test record"}, headers=_h("system_admin", sub=reviewer))
    assert voided.status_code == 200, voided.text
    detail = (await client.get(f"/finance/v1/vendor-credits/{cid}", headers=_h())).json()
    assert detail["uploaded_by_name"] == "Rita Recorder"
    assert detail["reviewed_by_name"] == "Victor Reviewer"


@pytest.mark.anyio
async def test_credits_recorded_without_a_name_are_named_on_read(client, db_session):
    """Every credit recorded before the fix has NULL names; the reads fill them
    in from the users table without rewriting the row."""
    from app.models.vendor_credit import VendorCredit
    recorder = await _seed_user(db_session, "Old Recorder")
    reviewer = await _seed_user(db_session, "Old Reviewer")
    row = _row(uploaded_by=recorder, uploaded_by_name=None, status="void",
               reviewed_by=reviewer, reviewed_by_name=None,
               reviewed_at=datetime.now(timezone.utc))
    cid = (await db_session.execute(
        sa.insert(VendorCredit.__table__).values(**row).returning(VendorCredit.__table__.c.id)
    )).scalar_one()

    detail = (await client.get(f"/finance/v1/vendor-credits/{cid}", headers=_h())).json()
    assert detail["uploaded_by_name"] == "Old Recorder"
    assert detail["reviewed_by_name"] == "Old Reviewer"

    listed = (await client.get("/finance/v1/vendor-credits", params={"status": "void"},
                               headers=_h())).json()["items"]
    mine = next(i for i in listed if i["id"] == str(cid))
    assert mine["uploaded_by_name"] == "Old Recorder"
    assert mine["reviewed_by_name"] == "Old Reviewer"

    stored = (await db_session.execute(
        sa.select(VendorCredit.uploaded_by_name).where(VendorCredit.id == cid))).scalar_one()
    assert stored is None
