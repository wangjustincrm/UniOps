"""Parts Catalog endpoint tests."""
import pytest

URL = "/api/v1/parts"


# ── Helpers ────────────────────────────────────────────────────────────────────

def _payload(**overrides):
    base = {
        "code": "PART-0001",
        "category": "Bearings",
        "name": "Deep Groove Ball Bearing 6205",
        "description": "25x52x15mm",
        "supplier": "SKF",
        "supplier_part_no": "6205-2RS",
        "supplier_item_id": None,
        "unit_price": "12.50",
        "unit": "EA",
    }
    base.update(overrides)
    return base


async def _create(client, **overrides):
    resp = await client.post(URL, json=_payload(**overrides))
    assert resp.status_code == 201, resp.text
    return resp.json()


# ── CRUD ───────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_list_parts_empty(admin_client):
    resp = await admin_client.get(URL)
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


@pytest.mark.asyncio
async def test_create_part(admin_client):
    part = await _create(admin_client, code="PART-CREATE-01")
    assert part["code"] == "PART-CREATE-01"
    assert part["category"] == "Bearings"
    assert part["is_active"] is True
    assert float(part["unit_price"]) == 12.50


@pytest.mark.asyncio
async def test_create_part_duplicate_code(admin_client):
    await _create(admin_client, code="PART-DUP-01")
    resp = await admin_client.post(URL, json=_payload(code="part-dup-01"))
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_get_part_by_id(admin_client):
    part = await _create(admin_client, code="PART-GET-01")
    resp = await admin_client.get(f"{URL}/{part['id']}")
    assert resp.status_code == 200
    assert resp.json()["id"] == part["id"]


@pytest.mark.asyncio
async def test_get_part_not_found(admin_client):
    resp = await admin_client.get(f"{URL}/00000000-0000-0000-0000-000000000000")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_update_part(admin_client):
    part = await _create(admin_client, code="PART-UPD-01", name="Old Name")
    resp = await admin_client.patch(f"{URL}/{part['id']}", json={"name": "New Name"})
    assert resp.status_code == 200
    assert resp.json()["name"] == "New Name"


@pytest.mark.asyncio
async def test_deactivate_part(admin_client):
    part = await _create(admin_client, code="PART-DEACT-01")
    resp = await admin_client.patch(f"{URL}/{part['id']}", json={"is_active": False})
    assert resp.status_code == 200
    assert resp.json()["is_active"] is False


@pytest.mark.asyncio
async def test_delete_part(admin_client):
    part = await _create(admin_client, code="PART-DEL-01")
    resp = await admin_client.delete(f"{URL}/{part['id']}")
    assert resp.status_code == 204
    resp2 = await admin_client.get(f"{URL}/{part['id']}")
    assert resp2.status_code == 404


@pytest.mark.asyncio
async def test_list_filter_by_category(admin_client):
    await _create(admin_client, code="PART-CAT-F", category="Filters")
    await _create(admin_client, code="PART-CAT-B", category="Bearings-X")
    resp = await admin_client.get(URL, params={"category": "Filters"})
    assert resp.status_code == 200
    codes = [p["code"] for p in resp.json()]
    assert "PART-CAT-F" in codes
    assert "PART-CAT-B" not in codes


@pytest.mark.asyncio
async def test_list_search(admin_client):
    await _create(admin_client, code="PART-SRCH-01", name="Unique Sprocket Widget")
    resp = await admin_client.get(URL, params={"search": "Sprocket"})
    assert resp.status_code == 200
    names = [p["name"] for p in resp.json()]
    assert any("Sprocket" in n for n in names)


@pytest.mark.asyncio
async def test_create_requires_auth(client):
    resp = await client.post(URL, json=_payload(code="PART-UNAUTH"))
    assert resp.status_code == 403


# ── CSV import / export ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_csv_import(admin_client):
    csv_data = (
        "code,category,name,description,supplier,supplier_part_no,supplier_item_id,unit_price,unit\n"
        "PART-IMP-01,Seals,Oil Seal 40x60x10,,NOK,TC-40-60-10,,8.75,EA\n"
        "PART-IMP-02,Filters,Air Filter,,Mann,C25114/1,,22.00,EA\n"
    )
    resp = await admin_client.post(
        f"{URL}/import",
        files={"file": ("parts.csv", csv_data.encode(), "text/csv")},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["created"] == 2
    assert data["updated"] == 0
    assert data["errors"] == []


@pytest.mark.asyncio
async def test_csv_import_upsert(admin_client):
    csv_create = (
        "code,category,name,description,supplier,supplier_part_no,supplier_item_id,unit_price,unit\n"
        "PART-UPS-01,Electrical,Relay 24V,,Omron,MY2N-J,,15.00,EA\n"
    )
    await admin_client.post(
        f"{URL}/import",
        files={"file": ("p.csv", csv_create.encode(), "text/csv")},
    )
    csv_update = (
        "code,category,name,description,supplier,supplier_part_no,supplier_item_id,unit_price,unit\n"
        "PART-UPS-01,Electrical,Relay 24V DC,,Omron,MY2N-J,,17.50,EA\n"
    )
    resp = await admin_client.post(
        f"{URL}/import",
        files={"file": ("p.csv", csv_update.encode(), "text/csv")},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["created"] == 0
    assert data["updated"] == 1


@pytest.mark.asyncio
async def test_csv_export(admin_client):
    await _create(admin_client, code="PART-EXP-01", name="Export Test Part")
    resp = await admin_client.get(f"{URL}/export")
    assert resp.status_code == 200
    assert "text/csv" in resp.headers["content-type"]
    assert "PART-EXP-01" in resp.text


# ── ISS-0385 ④: column names of the page, and prices PRD 3.5 refuses ──────────

async def _import(client, csv_text: str):
    resp = await client.post(f"{URL}/import",
                             files={"file": ("p.csv", csv_text.encode("utf-8-sig"), "text/csv")})
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _by_code(client, code: str):
    items = (await client.get(URL, params={"search": code, "page_size": 100})).json()["items"]
    return next((p for p in items if p["code"] == code), None)


@pytest.mark.asyncio
async def test_csv_import_understands_the_column_names_shown_on_the_page(admin_client):
    data = await _import(admin_client, (
        "code,category,name,description,supplier,supplierPartNo,supplierItemId,unitPrice,unit\n"
        "PART-CAMEL-1,Seals,Oil Seal,,NOK,TC-40,B0001,8.75,EA\n"))
    assert (data["created"], data["updated"], data["errors"]) == (1, 0, [])
    part = await _by_code(admin_client, "PART-CAMEL-1")
    assert float(part["unit_price"]) == 8.75
    assert part["supplier_part_no"] == "TC-40" and part["supplier_item_id"] == "B0001"


@pytest.mark.asyncio
async def test_csv_import_reads_back_its_own_export(admin_client):
    await _import(admin_client, (
        "code,category,name,description,supplier,supplier_part_no,supplier_item_id,unit_price,unit\n"
        "PART-ROUND-1,Seals,Oil Seal,,NOK,TC-41,B0002,9.10,EA\n"))
    exported = (await admin_client.get(f"{URL}/export")).text
    header, *rows = exported.splitlines()
    mine = next(r for r in rows if r.startswith("PART-ROUND-1,"))
    data = await _import(admin_client, f"{header}\n{mine}\n")
    assert (data["created"], data["updated"], data["errors"]) == (0, 1, [])
    assert float((await _by_code(admin_client, "PART-ROUND-1"))["unit_price"]) == 9.10


@pytest.mark.asyncio
async def test_csv_import_refuses_bad_prices_row_by_row(admin_client):
    data = await _import(admin_client, (
        "code,category,name,description,supplier,supplierPartNo,supplierItemId,unitPrice,unit\n"
        "PART-BAD-1,Seals,Good,,NOK,A1,,0,EA\n"
        "PART-BAD-2,Seals,Negative,,NOK,A2,,-5,EA\n"
        "PART-BAD-3,Seals,Word,,NOK,A3,,abc,EA\n"
        "PART-BAD-4,Seals,NaN,,NOK,A4,,NaN,EA\n"
        "PART-BAD-5,Seals,Empty price means 0 as before,,NOK,A5,,,EA\n"
        ",Seals,No code,,NOK,A6,,1,EA\n"))
    assert data["created"] == 2 and data["updated"] == 0
    assert data["errors"] == [
        'Row 3 (PART-BAD-2): Unit Price must be 0 or more, got "-5".',
        'Row 4 (PART-BAD-3): Unit Price must be a number, got "abc".',
        'Row 5 (PART-BAD-4): Unit Price must be a number, got "NaN".',
        "Row 7: Part Code is empty.",
    ]
    for n in (1, 5):
        assert float((await _by_code(admin_client, f"PART-BAD-{n}"))["unit_price"]) == 0
    for n in (2, 3, 4):
        assert await _by_code(admin_client, f"PART-BAD-{n}") is None


@pytest.mark.asyncio
async def test_a_refused_price_does_not_change_an_existing_part(admin_client):
    head = "code,category,name,description,supplier,supplierPartNo,supplierItemId,unitPrice,unit\n"
    await _import(admin_client, head + "PART-KEEP-1,Seals,Keep,,NOK,K1,,12.50,EA\n")
    data = await _import(admin_client, head + "PART-KEEP-1,Seals,Changed,,NOK,K1,,-1,EA\n")
    assert data["updated"] == 0 and len(data["errors"]) == 1
    part = await _by_code(admin_client, "PART-KEEP-1")
    assert float(part["unit_price"]) == 12.5 and part["name"] == "Keep"

# ── ISS-0412 ① ③ ④ ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_add_part_saves_the_inactive_choice(admin_client):
    """① Add Part with Status = Inactive was saved as Active."""
    part = await _create(admin_client, code="PART-INACT-1", is_active=False)
    assert part["is_active"] is False
    got = (await admin_client.get(f"{URL}/{part['id']}")).json()
    assert got["is_active"] is False
    # Not sending it still gives an Active part, as before.
    assert (await _create(admin_client, code="PART-ACT-1"))["is_active"] is True


@pytest.mark.asyncio
async def test_csv_without_a_price_keeps_the_existing_price(admin_client):
    """③ No unitPrice column, or a blank cell, kept nothing: the price became 0.00."""
    head = "code,category,name,description,supplier,supplierPartNo,supplierItemId,unitPrice,unit\n"
    await _import(admin_client, head + "PART-PRICE-1,Seals,P1,,NOK,K1,,12.34,EA\n"
                                       "PART-PRICE-2,Seals,P2,,NOK,K2,,5.00,EA\n")
    no_col = "code,category,name,description,supplier,supplierPartNo,supplierItemId,unit\n"
    data = await _import(admin_client, no_col + "PART-PRICE-1,Seals,P1 renamed,,NOK,K1,,EA\n")
    assert (data["created"], data["updated"], data["errors"]) == (0, 1, [])
    p1 = await _by_code(admin_client, "PART-PRICE-1")
    assert float(p1["unit_price"]) == 12.34 and p1["name"] == "P1 renamed"

    data = await _import(admin_client, head + "PART-PRICE-2,Seals,P2,,NOK,K2,,,EA\n")
    assert (data["updated"], data["errors"]) == (1, [])
    assert float((await _by_code(admin_client, "PART-PRICE-2"))["unit_price"]) == 5.0

    # A price that IS given still replaces the old one, 0 included.
    await _import(admin_client, head + "PART-PRICE-2,Seals,P2,,NOK,K2,,0,EA\n")
    assert float((await _by_code(admin_client, "PART-PRICE-2"))["unit_price"]) == 0

    # A new part without a price: 0, as before.
    data = await _import(admin_client, no_col + "PART-PRICE-3,Seals,P3,,NOK,K3,,EA\n")
    assert data["created"] == 1
    assert float((await _by_code(admin_client, "PART-PRICE-3"))["unit_price"]) == 0


@pytest.mark.asyncio
async def test_csv_row_without_supplier_part_no_is_refused(admin_client):
    """④ PRD 3.5: Supplier Part No remains a required field and a CSV column."""
    head = "code,category,name,description,supplier,supplierPartNo,supplierItemId,unitPrice,unit\n"
    await _import(admin_client, head + "PART-SPN-2,Seals,Old,,NOK,OLD-NO,,3.00,EA\n")
    data = await _import(admin_client, head + (
        "PART-SPN-1,Seals,No supplier no,,NOK,,,1.00,EA\n"
        "PART-SPN-2,Seals,Blanked,,NOK,  ,,3.00,EA\n"
        "PART-SPN-3,Seals,Fine,,NOK,OK-3,,1.00,EA\n"))
    assert (data["created"], data["updated"]) == (1, 0)
    assert data["errors"] == [
        "Row 2 (PART-SPN-1): Supplier Part No is empty.",
        "Row 3 (PART-SPN-2): Supplier Part No is empty.",
    ]
    assert await _by_code(admin_client, "PART-SPN-1") is None
    p2 = await _by_code(admin_client, "PART-SPN-2")
    assert p2["supplier_part_no"] == "OLD-NO" and p2["name"] == "Old"
