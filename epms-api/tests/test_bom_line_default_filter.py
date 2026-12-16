"""ISS-0281: "what is X made of" — every bom_line query failed in a real database.

bom_line applies the default-version filter bom.is_default, an expression over
nc_source_pk. The real bom_lines table has an nc_source_pk of its own (as boms
and nc_bom do), so the unqualified name was ambiguous once bom_lines was joined
to boms. The test DB builds bom_lines from the ontology's field list, which has
no such column, so nothing caught it. Here the column is added as in the real
table before asking.
"""
import uuid

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def _seed(test_engine):
    tag = uuid.uuid4().hex[:6]
    sf = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with sf() as db:
        # As in the real schema (mdm-api's BomLine model has nc_source_pk).
        await db.execute(sa.text(
            "ALTER TABLE bom_lines ADD COLUMN IF NOT EXISTS nc_source_pk varchar(50)"))
        for version, default, component in (("1.0", "N", "OLD"), ("1.1", "Y", "NEW")):
            pk, bom_id = f"F81-{tag}-{version}", uuid.uuid4()
            await db.execute(sa.text("INSERT INTO nc_bom (nc_source_pk, hbdefault) VALUES (:pk, :d)"),
                             {"pk": pk, "d": default})
            await db.execute(sa.text(
                "INSERT INTO boms (id, nc_source_pk, product_material_code, version, status, created_at) "
                "VALUES (:id, :pk, :prod, :v, 'approved', now())"),
                {"id": bom_id, "pk": pk, "prod": f"F81-{tag}", "v": version})
            await db.execute(sa.text(
                "INSERT INTO bom_lines (id, bom_id, line_no, component_material_code, qty_per,"
                " effective_from, created_at, nc_source_pk) "
                "VALUES (:id, :b, 1, :c, 1, '2026-01-01', now(), :lpk)"),
                {"id": uuid.uuid4(), "b": bom_id, "c": f"F81-{tag}-{component}", "lpk": f"{pk}-L1"})
        await db.commit()
    return tag


async def test_what_is_it_made_of_answers_from_the_default_version(test_engine, admin_client):
    tag = await _seed(test_engine)
    r = await admin_client.post("/api/v1/assistant/query", json={
        "entity": "bom_line", "select": ["component_material_code"],
        "where": [{"field": "bom.product_material_code", "op": "eq", "value": f"F81-{tag}"}]})
    assert r.status_code == 200, r.text
    assert [row["component_material_code"] for row in r.json()["rows"]] == [f"F81-{tag}-NEW"]


async def test_asking_about_versions_still_shows_all_components(test_engine, admin_client):
    tag = await _seed(test_engine)
    r = await admin_client.post("/api/v1/assistant/query", json={
        "entity": "bom_line", "select": ["component_material_code"],
        "where": [{"field": "bom.product_material_code", "op": "eq", "value": f"F81-{tag}"},
                  {"field": "bom.version", "op": "in", "value": ["1.0", "1.1"]}]})
    assert r.status_code == 200, r.text
    assert sorted(row["component_material_code"] for row in r.json()["rows"]) == [
        f"F81-{tag}-NEW", f"F81-{tag}-OLD"]
