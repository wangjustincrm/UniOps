"""ISS-0362: a vendor's Max Prepayment % can be saved (VND-006).
ISS-0378: CSV import changes only what the file says on an existing vendor
(VND-004); the defaults are for new vendors."""
from uuid import uuid4

import pytest

URL = "/api/v1/vendors"


def _body(**over):
    return {"code": f"VI-{uuid4().hex[:8].upper()}", "name": "Import Vendor",
            "category": "Parts", "contact_name": "Ann", "contact_email": "ann@v.com",
            "remittance_email": "pay@v.com", "phone": "555-0100", "address": "1 Main St",
            "payment_terms": "net60", "currency": "USD", "notes": "keep me", **over}


async def _create(client, **over):
    r = await client.post(URL, json=_body(**over))
    assert r.status_code == 201, r.text
    return r.json()


async def _import(client, text: str):
    r = await client.post(f"{URL}/import", files={"file": ("v.csv", text.encode(), "text/csv")})
    assert r.status_code == 200, r.text
    return r.json()


async def _get(client, vendor_id):
    return (await client.get(f"{URL}/{vendor_id}")).json()


# ── ISS-0362 ──────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_vendor_created_with_its_own_prepayment_cap(admin_client):
    v = await _create(admin_client, payment_terms="prepayment", max_prepayment_pct=50)
    assert float(v["max_prepayment_pct"]) == 50


@pytest.mark.asyncio
async def test_prepayment_cap_set_changed_and_removed_on_edit(admin_client):
    v = await _create(admin_client)
    for pct in (30, 45.5):
        r = await admin_client.patch(f"{URL}/{v['id']}", json={"max_prepayment_pct": pct})
        assert r.status_code == 200, r.text
        assert float(r.json()["max_prepayment_pct"]) == pct
    # The form sends null for an emptied box: back to the system-wide cap.
    r = await admin_client.patch(f"{URL}/{v['id']}", json={"max_prepayment_pct": None})
    assert r.status_code == 200, r.text
    assert r.json()["max_prepayment_pct"] is None
    # Not sent → unchanged.
    await admin_client.patch(f"{URL}/{v['id']}", json={"max_prepayment_pct": 20})
    r = await admin_client.patch(f"{URL}/{v['id']}", json={"name": "Renamed"})
    assert float(r.json()["max_prepayment_pct"]) == 20


# ── ISS-0378 ──────────────────────────────────────────────────────────────────

KEPT = ("contact_name", "contact_email", "remittance_email", "phone", "address",
        "payment_terms", "currency", "notes", "is_active", "erp_id", "max_prepayment_pct")


@pytest.mark.asyncio
async def test_import_leaves_columns_that_are_not_in_the_file(admin_client):
    v = await _create(admin_client, is_active=False, erp_id=f"E{uuid4().hex[:6]}")
    assert v["is_active"] is False
    out = await _import(admin_client, f"code,name,category\n{v['code']},New Name,Services\n")
    assert (out["created"], out["updated"], out["errors"]) == (0, 1, [])
    after = await _get(admin_client, v["id"])
    assert (after["name"], after["category"]) == ("New Name", "Services")
    assert {k: after[k] for k in KEPT} == {k: v[k] for k in KEPT}


@pytest.mark.asyncio
async def test_import_blank_cell_keeps_the_old_value(admin_client):
    v = await _create(admin_client, is_active=False)
    out = await _import(
        admin_client,
        "code,erpId,name,category,contactName,contactEmail,remittanceEmail,phone,address,"
        "paymentTerms,currency,notes,isActive\n"
        f"{v['code']},,{v['name']},{v['category']},,,,,,,,, \n")
    assert (out["updated"], out["errors"]) == (1, [])
    after = await _get(admin_client, v["id"])
    assert {k: after[k] for k in KEPT} == {k: v[k] for k in KEPT}


@pytest.mark.asyncio
async def test_import_updates_the_columns_that_are_filled_in(admin_client):
    v = await _create(admin_client)
    out = await _import(
        admin_client,
        "code,name,category,contactEmail,paymentTerms,isActive\n"
        f"{v['code']},{v['name']},{v['category']},new@v.com,Net 21,false\n")
    assert (out["updated"], out["errors"]) == (1, [])
    after = await _get(admin_client, v["id"])
    assert after["contact_email"] == "new@v.com"
    assert after["payment_terms"] == "net21"
    assert after["is_active"] is False
    assert after["contact_name"] == "Ann"


@pytest.mark.asyncio
async def test_import_row_shorter_than_the_header_is_accepted(admin_client):
    v = await _create(admin_client)
    out = await _import(
        admin_client, f"code,name,category,paymentTerms,isActive\n{v['code']},Short,Parts\n")
    assert (out["updated"], out["errors"]) == (1, [])
    after = await _get(admin_client, v["id"])
    assert (after["name"], after["payment_terms"]) == ("Short", "net60")


@pytest.mark.asyncio
async def test_import_new_vendor_still_gets_the_defaults(admin_client):
    code = f"VN-{uuid4().hex[:8].upper()}"
    out = await _import(admin_client, f"code,name,category\n{code},Brand New,Parts\n")
    assert (out["created"], out["updated"], out["errors"]) == (1, 0, [])
    item = next(i for i in (await admin_client.get(URL, params={"search": code})).json()["items"]
                if i["code"] == code)
    assert (item["payment_terms"], item["currency"], item["is_active"]) == ("net30", "CAD", True)
    assert (item["contact_name"], item["contact_email"]) == ("", "")


@pytest.mark.asyncio
async def test_import_reports_a_bad_row_and_takes_the_rest(admin_client):
    v = await _create(admin_client)
    out = await _import(
        admin_client,
        "code,name,category,paymentTerms\n"
        f"{v['code']},{v['name']},Parts,someday\n,No Code,Parts,\n"
        f"{v['code']},Good,Parts,\n")
    assert out["updated"] == 1 and len(out["errors"]) == 2
    assert (await _get(admin_client, v["id"]))["name"] == "Good"
