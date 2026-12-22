"""Vendor endpoints."""
import csv
import io
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, status
from fastapi.responses import StreamingResponse

from app.core.deps import BearerToken, CurrentUserPayload, SessionDep, require_permission
from app.crud import vendor as vendor_crud
from app.schemas.vendor import (
    ErpVendorImportError,
    ErpVendorImportRequest,
    ErpVendorImportResponse,
    VendorCreate,
    VendorCsvRow,
    VendorImportResult,
    VendorListResponse,
    VendorResponse,
    VendorUpdate,
)
from app.services.mdm_client import MdmClient, MdmError

router = APIRouter(prefix="/vendors", tags=["vendors"])

WriteDep = Annotated[dict, Depends(require_permission("vendor_master"))]


# Vendor master is OWNED by mdm-api (B3 / P1): EPMS authorizes the caller
# (vendor_master matrix permission) then forwards writes to mdm /partners —
# the single writer of business_partners. Reads stay local (shared DB).
def _partner_payload(body) -> dict:
    """Map a Vendor create/CSV row to an mdm PartnerCreate payload (supplier).
    mode="json": the payload is posted as JSON, which a Decimal is not (ISS-0362)."""
    data = body.model_dump(mode="json", exclude_none=True)
    data["is_supplier"] = True
    return data


def _vendor_error(exc: MdmError, poid: str | None = None) -> str:
    """The text a user reads for a refused vendor write. A repeated POID
    (VND-001) is said in plain words — mdm-api's own "mdm-api error 409:
    Partner code 'X' already exists" is internal wording (ISS-0420)."""
    if exc.status == 409:
        return (f"A vendor with POID '{poid}' already exists." if poid
                else "A vendor with this POID already exists.")
    return str(exc)


def _mdm_http(exc: MdmError, poid: str | None = None) -> HTTPException:
    code = exc.status if exc.status in (403, 404, 409, 422) else 502
    return HTTPException(status_code=code, detail=_vendor_error(exc, poid))


@router.get("", response_model=VendorListResponse)
async def list_vendors(
    db: SessionDep,
    _: CurrentUserPayload,
    search: str | None = Query(default=None),
    category: str | None = Query(default=None),
    active_only: bool = False,
    # The Vendors page's "Inactive" tab. It used to fetch a page of ALL vendors
    # and drop the active ones in the browser, so the tab showed a near-empty
    # page while the pager counted every vendor.
    inactive_only: bool = False,
    sort: str | None = Query(default=None, description="Key of crud.vendor.VENDOR_SORTABLE; unknown -> 422"),
    dir: Literal["asc", "desc"] = Query(default="asc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=5, le=2000),
):
    items, total = await vendor_crud.get_all(
        db, search=search, category=category, active_only=active_only,
        inactive_only=inactive_only, sort=sort, dir=dir,
        page=page, page_size=page_size,
    )
    return VendorListResponse(items=items, total=total)


@router.post("", response_model=VendorResponse, status_code=status.HTTP_201_CREATED)
async def create_vendor(body: VendorCreate, db: SessionDep, _: WriteDep, token: BearerToken):
    async with MdmClient(bearer_token=token) as mdm:
        try:
            created = await mdm.create_partner(_partner_payload(body))
        except MdmError as e:
            raise _mdm_http(e, body.code)
    # mdm committed to the shared table; read it back through the EPMS view
    vendor = await vendor_crud.get_by_id(db, uuid.UUID(created["id"]))
    return vendor


# ── CSV export ─────────────────────────────────────────────────────────────────

@router.get("/export")
async def export_vendors(db: SessionDep, _: CurrentUserPayload):
    """Download all vendors as CSV."""
    vendors = await vendor_crud.get_all_for_export(db)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "code", "erpId", "name", "category", "contactName", "contactEmail",
        "remittanceEmail", "phone", "address", "paymentTerms", "currency",
        "notes", "isActive",
    ])
    for v in vendors:
        writer.writerow([
            v.code, v.erp_id or "", v.name, v.category, v.contact_name, v.contact_email,
            v.remittance_email or "", v.phone or "", v.address or "", v.payment_terms,
            v.currency, v.notes or "", str(v.is_active).lower(),
        ])

    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=vendors.csv"},
    )


# ── CSV import ─────────────────────────────────────────────────────────────────

# CSV column → VendorCsvRow field.
_CSV_FIELDS = {
    "code": "code", "erpId": "erp_id", "name": "name", "category": "category",
    "contactName": "contact_name", "contactEmail": "contact_email",
    "remittanceEmail": "remittance_email", "phone": "phone", "address": "address",
    "paymentTerms": "payment_terms", "currency": "currency", "notes": "notes",
    "isActive": "is_active",
}


@router.post("/import", response_model=VendorImportResult)
async def import_vendors(file: UploadFile, db: SessionDep, _: WriteDep, token: BearerToken):
    """
    Upload a CSV to upsert vendors. Updates existing by code, creates new ones.

    Required columns: code, name, category
    Optional columns: erpId, contactName, contactEmail, remittanceEmail, phone, address, paymentTerms, currency, notes, isActive

    On an existing vendor only the columns in the file with a filled-in cell are
    changed; the defaults (net30, CAD, active) are for new vendors (ISS-0378).
    """
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="File must be a .csv")

    content = await file.read()
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="File must be UTF-8 encoded")

    reader = csv.DictReader(io.StringIO(text))
    required = {"code", "name", "category"}
    if reader.fieldnames is None or not required.issubset(set(reader.fieldnames)):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Missing required columns: {sorted(required)}",
        )

    rows: list[VendorCsvRow] = []
    parse_errors: list[str] = []
    for i, raw in enumerate(reader, start=2):
        try:
            # Only what the row says: a field left out stays unset, so an
            # update sends nothing for it and a create takes the schema default.
            cells = {field: (raw.get(col) or "").strip() for col, field in _CSV_FIELDS.items()}
            given: dict = {f: v for f, v in cells.items() if v or f in ("code", "name", "category")}
            if "is_active" in given:
                given["is_active"] = given["is_active"].lower() not in ("false", "0", "no", "inactive")
            rows.append(VendorCsvRow(**given))
        except Exception as e:
            parse_errors.append(f"Row {i}: {e}")

    # Upsert through mdm (the owner): match by code → PATCH, else POST.
    created = updated = 0
    write_errors: list[str] = []
    async with MdmClient(bearer_token=token) as mdm:
        for row in rows:
            try:
                existing = await mdm.find_partner_by_code(row.code)
                if existing:
                    await mdm.update_partner(existing["id"], row.model_dump(mode="json", exclude_unset=True))
                    updated += 1
                else:
                    await mdm.create_partner(_partner_payload(row))
                    created += 1
            except MdmError as e:
                write_errors.append(f"{row.code}: {_vendor_error(e, row.code)}")

    return VendorImportResult(created=created, updated=updated,
                              errors=parse_errors + write_errors)


# ── Likely duplicates ─────────────────────────────────────────────────────────

@router.get("/similar")
async def similar_vendors(
    db: SessionDep,
    _: WriteDep,
    name: str | None = Query(default=None),
    erp_id: str | None = Query(default=None),
    exclude_id: uuid.UUID | None = Query(default=None),
):
    """Vendors with the same name (ignoring case / spaces) or the same ERP ID
    as the one being added or edited by hand. The Vendors page shows a warning
    the user can confirm through — not a block: VND-001 refuses only a repeated
    POID and VND-007 checks the ERP ID only on From ERP (ISS-0268)."""
    by_name, by_erp = await vendor_crud.find_similar(
        db, name=name, erp_id=erp_id, exclude_id=exclude_id)

    def brief(v):
        return {"id": str(v.id), "code": v.code, "name": v.name,
                "erp_id": v.erp_id, "is_active": v.is_active}
    return {"name_matches": [brief(v) for v in by_name],
            "erp_id_matches": [brief(v) for v in by_erp]}


# ── Single vendor ──────────────────────────────────────────────────────────────

@router.get("/{vendor_id}", response_model=VendorResponse)
async def get_vendor(vendor_id: uuid.UUID, db: SessionDep, _: CurrentUserPayload):
    vendor = await vendor_crud.get_by_id(db, vendor_id)
    if vendor is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor not found")
    return vendor


@router.patch("/{vendor_id}", response_model=VendorResponse)
async def update_vendor(vendor_id: uuid.UUID, body: VendorUpdate, db: SessionDep,
                        _: WriteDep, token: BearerToken):
    if await vendor_crud.get_by_id(db, vendor_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor not found")
    data = body.model_dump(mode="json", exclude_none=True)
    # The form sends null for an emptied Max Prepayment %: back to the
    # system-wide cap (VND-006), not "unchanged".
    if "max_prepayment_pct" in body.model_fields_set:
        data["max_prepayment_pct"] = data.get("max_prepayment_pct")
    async with MdmClient(bearer_token=token) as mdm:
        try:
            await mdm.update_partner(str(vendor_id), data)
        except MdmError as e:
            raise _mdm_http(e, data.get("code"))
    return await vendor_crud.get_by_id(db, vendor_id)


# ── ERP MDM import ─────────────────────────────────────────────────────────────

@router.post("/import-from-erp", response_model=ErpVendorImportResponse)
async def import_vendors_from_erp(
    body: ErpVendorImportRequest,
    db: SessionDep,
    _: WriteDep,
    token: BearerToken,
):
    created = 0
    errors: list[ErpVendorImportError] = []

    async with MdmClient(bearer_token=token) as mdm:
        for code in body.erp_supplier_codes:
            try:
                supplier = await mdm.get_supplier(code)
            except Exception as e:
                errors.append(ErpVendorImportError(erp_supplier_code=code, reason=f"mdm error: {e}"))
                continue
            if not supplier:
                errors.append(ErpVendorImportError(erp_supplier_code=code, reason="ERP supplier not in mdm-api mirror"))
                continue
            # Dedup by ERP id (the exact ERP supplier code we store in erp_id),
            # NOT get_by_code: get_by_code strips leading zeros, so an ERP code like
            # "0000415" would falsely match an unrelated vendor whose internal code
            # is "415" and wrongly block the import.
            if await vendor_crud.get_by_erp_id(db, code):
                errors.append(ErpVendorImportError(erp_supplier_code=code, reason=f"A vendor with ERP ID '{code}' already exists."))
                continue
            try:
                await mdm.create_partner({
                    "code": code, "erp_id": code,
                    "name": supplier.get("supplier_name") or code,
                    "category": body.defaults.category,
                    "contact_name": supplier.get("supplier_name") or code,
                    "contact_email": f"{code}@erp.local",
                    "phone": supplier.get("supplier_tel"),
                    "address": supplier.get("supplier_address"),
                    "payment_terms": body.defaults.payment_terms,
                    "currency": body.defaults.currency,
                    "is_active": True, "is_supplier": True,
                })
                created += 1
            except MdmError as e:
                errors.append(ErpVendorImportError(erp_supplier_code=code, reason=_vendor_error(e, code)))

    return ErpVendorImportResponse(created=created, errors=errors)
