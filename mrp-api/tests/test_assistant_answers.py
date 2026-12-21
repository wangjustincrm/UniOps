"""mrp-api's answers for the assistant: POST /assistant-data/answer/{plan,producible}
(assistant split, step 3.7).

The numbers asserted are those of epms-api/tests/test_plan_explanation.py and
test_producible_view.py, where the two modules came from. Permissions go through
the real matrix reading (uniops_authz), on identity's tables made here by hand, as
are mdm-api's recipe tables: neither is in mrp-api's own migrations.
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
import sqlalchemy as sa
from jose import jwt

from app.core.config import Settings, settings
from app.models.mps import MrpMpsLine, MrpMpsRun
from app.models.wms_inventory import WmsInventoryLot
from app.services import assistant_answers, plan_view
from app.services import producible_view as pv
from tests.conftest import _token

URL = "/api/v1/assistant-data/answer/"
PLAN = {"material": None, "month": None, "week": None}
MAKE = {"product": "P1", "exclude": []}

PLANNER, ADDED, LOCKED = (_token(uuid.UUID(int=n), role) for n, role in (
    (1, "planner"), (2, "requester"), (3, "locked_role")))
INVENTORY, ADMIN, RETIRED = (_token(uuid.UUID(int=n), role) for n, role in (
    (4, "storekeeper"), (5, "system_admin"), (6, "requester")))

# identity's matrix: what uniops_authz reads. system_admin holds nothing here, so a
# shortcut for the role would show.
IDENTITY = (
    "CREATE TABLE permission_defs (key varchar(100) PRIMARY KEY)",
    "CREATE TABLE role_defs (code varchar(50) PRIMARY KEY, is_active boolean NOT NULL)",
    "CREATE TABLE user_roles (user_id uuid NOT NULL, role_code varchar(50) NOT NULL)",
    "CREATE TABLE role_permissions (role_code varchar(50), permission_key varchar(100))",
    "CREATE TABLE role_permission_locks (role_code varchar(50), permission_key varchar(100))",
    "INSERT INTO permission_defs VALUES ('mrp.report.view'), ('inventory.view')",
    "INSERT INTO role_defs VALUES ('planner', true), ('requester', true), ('locked_role', true),"
    " ('storekeeper', true), ('system_admin', true), ('old_planner', false)",
    "INSERT INTO role_permissions VALUES ('planner', 'mrp.report.view'),"
    " ('old_planner', 'mrp.report.view'), ('storekeeper', 'inventory.view')",
    "INSERT INTO role_permission_locks VALUES ('locked_role', 'mrp.report.view')",
    f"INSERT INTO user_roles VALUES ('{uuid.UUID(int=2)}', 'planner'),"
    f" ('{uuid.UUID(int=6)}', 'old_planner')",
)
# mdm-api's recipe tables (0010, 0011, 0015, 0018), the columns the types matter
# for. qty_per is numeric(24, 10) there; unscaled here so a seeded 6 reads "6".
RECIPES = (
    "CREATE TABLE boms (id uuid PRIMARY KEY, product_material_code varchar(50) NOT NULL,"
    " bom_type varchar(20), version varchar(30), status varchar(20) NOT NULL DEFAULT 'approved',"
    " effective_from date, effective_to date, batch_output_qty numeric(24, 8),"
    " nc_source_pk varchar(50) NOT NULL UNIQUE)",
    "CREATE TABLE bom_lines (id uuid PRIMARY KEY DEFAULT gen_random_uuid(),"
    " bom_id uuid NOT NULL REFERENCES boms (id), line_no integer NOT NULL,"
    " component_material_code varchar(50) NOT NULL, qty_per numeric NOT NULL, uom varchar(20),"
    " scrap_rate numeric(10, 4) NOT NULL DEFAULT 0, effective_from date, effective_to date,"
    " nc_source_pk varchar(50) UNIQUE)",
    "CREATE TABLE nc_bom (nc_source_pk varchar(50) UNIQUE NOT NULL, hbdefault varchar(5))",
)


@pytest.fixture
async def db(db_session):
    for ddl in IDENTITY + RECIPES:
        await db_session.execute(sa.text(ddl))
    await db_session.commit()
    return db_session


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "ASSISTANT_ANSWERS_ENABLED", True)


async def _post(client, name, body, token=PLANNER):
    return await client.post(URL + name, json=body, headers={"Authorization": f"Bearer {token}"})


async def _ask(client, name, body, token=PLANNER):
    r = await _post(client, name, body, token)
    assert r.status_code == 200, r.text
    return r.json()


# ── What exists ──────────────────────────────────────────────────────────────

def test_exactly_these_two_are_served_and_remotely():
    assert {n: f.remote for n, f in assistant_answers.ANSWERS.served.items()} == {
        "plan": True, "producible": True}


def test_the_endpoint_is_off_by_default():
    assert Settings.model_fields["ASSISTANT_ANSWERS_ENABLED"].default is False


@pytest.mark.parametrize("name,body", [("plan", PLAN), ("producible", MAKE)])
async def test_off_it_answers_404(client, db, name, body):
    assert settings.ASSISTANT_ANSWERS_ENABLED is False
    assert (await _post(client, name, body)).status_code == 404


async def test_without_an_access_token_nothing_is_answered(client, db, enabled):
    assert (await client.post(URL + "plan", json=PLAN)).status_code in (401, 403)
    assert (await _post(client, "plan", PLAN, "not-a-token")).status_code == 401
    refresh = jwt.encode({"sub": str(uuid.UUID(int=1)), "role": "planner", "type": "refresh"},
                         settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    assert (await _post(client, "plan", PLAN, refresh)).status_code == 401


@pytest.mark.parametrize("name", ["nope", "_plan", "inbox", "__class__", "Plan"])
async def test_an_unknown_name_is_404(client, db, enabled, name):
    assert (await _post(client, name, {})).status_code == 404


async def test_what_is_not_marked_remote_is_404(client, db, enabled, monkeypatch):
    async def local(c):
        raise AssertionError("asked")
    local.scoped, local.remote, local.arguments = False, False, None
    monkeypatch.setitem(assistant_answers.ANSWERS.served, "local_only", local)
    assert (await _post(client, "local_only", {})).status_code == 404


@pytest.mark.parametrize("extra", ["scope", "user", "user_id", "db", "token", "c", "perms"])
@pytest.mark.parametrize("name,body", [("plan", PLAN), ("producible", MAKE)])
async def test_anything_extra_in_the_body_is_refused(client, db, enabled, name, body, extra):
    r = await _post(client, name, {**body, extra: {"perms": {"mrp.report.view": True}}}, INVENTORY)
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("name,body", [
    ("plan", {}), ("plan", {**PLAN, "material": 5}), ("plan", {**PLAN, "material": "x" * 201}),
    ("plan", {**PLAN, "month": ["2026-10"]}), ("plan", {**PLAN, "week": "x" * 65}),
    ("producible", {}), ("producible", {**MAKE, "product": None}), ("producible", {**MAKE, "product": 5}),
    ("producible", {**MAKE, "exclude": "M1"}), ("producible", {**MAKE, "exclude": None}),
    ("producible", {**MAKE, "exclude": [1]}), ("producible", {**MAKE, "exclude": ["x" * 81]}),
    ("producible", {**MAKE, "exclude": ["x"] * 101}),
])
async def test_wrong_arguments_are_refused(client, db, enabled, name, body):
    assert (await _post(client, name, body)).status_code == 422


# ── Who may ask ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,body", [("plan", PLAN), ("producible", MAKE)])
@pytest.mark.parametrize("token,seen", [
    (PLANNER, True), (ADDED, True), (LOCKED, True),
    (INVENTORY, False), (ADMIN, False), (RETIRED, False), (_token(uuid.UUID(int=7), "requester"), False),
], ids=["granted", "additional_role", "locked_grant", "inventory_view_only", "system_admin_without_it",
        "inactive_role", "nothing"])
async def test_mrp_report_view_and_nothing_else(client, db, enabled, name, body, token, seen):
    answer = await _ask(client, name, body, token)
    if seen:
        assert answer == {"plan": {"explained": []}, "producible": {"result": None}}[name]
    else:
        assert answer == {"denied": True}


async def test_denied_comes_before_anything_is_read(client, db, enabled, monkeypatch):
    async def never(*_, **__):
        raise AssertionError("read")
    monkeypatch.setattr(plan_view, "find_lines", never)
    monkeypatch.setattr(pv, "how_many_can_we_make", never)
    assert await _ask(client, "plan", PLAN, INVENTORY) == {"denied": True}
    assert await _ask(client, "producible", MAKE, INVENTORY) == {"denied": True}
    assert await _ask(client, "producible", {**MAKE, "product": ""}, INVENTORY) == {"denied": True}


# ── plan ─────────────────────────────────────────────────────────────────────

S0102 = {"material_code": "S0102", "demand_month": "2026-10", "plan_week_start": date(2026, 10, 12),
         "plan_week_month": "2026-10", "qty": Decimal("619"), "demand_forecast": Decimal("4990"),
         "opening_stock": Decimal("4371")}


async def _plan_lines(db, *lines, default=True):
    run = MrpMpsRun(run_no=f"AA-{uuid.uuid4().hex[:8]}", forecast_version_id=uuid.uuid4(),
                    horizon_start_month="2026-09", is_default=default)
    db.add(run)
    await db.flush()
    db.add_all(MrpMpsLine(run_id=run.id, **{**S0102, **line}) for line in lines)
    await db.commit()


async def _line(client, db, **line):
    """One line of the plan in force, as the endpoint explains it."""
    await _plan_lines(db, line)
    (out,) = (await _ask(client, "plan", PLAN))["explained"]
    return out


def _values(out):
    return [Decimal(s["value"]) for s in out["steps"]]


async def test_the_plain_case_walks_demand_to_quantity(client, db, enabled):
    # The whole answer: quantities as text at the column's scale, dates as ISO text.
    assert await _line(client, db) == {
        "material_code": "S0102", "demand_month": "2026-10", "plan_week_start": "2026-10-12",
        "steps": [
            {"label": "Forecast demand for this month", "value": "4990.000"},
            {"label": "Opening stock available", "value": "4371.000"},
            {"label": "Net requirement (demand less what is already there)", "value": "619.000"},
            {"label": "Planned quantity", "value": "619.000"}],
        "arithmetic_accounts_for_it": True, "weeks_early": 0, "prebuild_reason": None,
        "reasons": [], "unexplained": False}


async def test_minimum_lot_surplus_is_part_of_the_arithmetic(client, db, enabled):
    out = await _line(client, db, qty=Decimal("14910"), demand_forecast=Decimal("7020"),
                      opening_stock=Decimal("0"), surplus_qty=Decimal("7890"))
    assert out["arithmetic_accounts_for_it"] is True and out["unexplained"] is False
    assert any("minimum lot" in s["label"] for s in out["steps"])
    assert _values(out) == [7020, 0, 7020, 7890, 14910]


async def test_a_zero_line_carries_the_reason_it_is_zero(client, db, enabled):
    out = await _line(client, db, qty=Decimal("0"), demand_forecast=Decimal("5890"),
                      opening_stock=Decimal("0"), carry_in_qty=Decimal("5890"), covered_by_carry=True)
    assert out["arithmetic_accounts_for_it"] is True
    assert "covered_by_carry" in {r["flag"] for r in out["reasons"]}
    assert any("carried in" in s["label"].lower() for s in out["steps"])


async def test_an_unaccounted_quantity_is_reported_as_unaccounted(client, db, enabled):
    out = await _line(client, db, qty=Decimal("9999"))
    assert out["arithmetic_accounts_for_it"] is False
    assert out["unexplained"] is True and out["reasons"] == []


async def test_a_flag_that_fires_brings_the_engines_own_words(client, db, enabled):
    out = await _line(client, db, **dict.fromkeys(plan_view.FLAG_MEANINGS, True),
                      weeks_early=2, prebuild_reason="capacity")
    assert out["reasons"] == [{"flag": f, "meaning": m} for f, m in plan_view.FLAG_MEANINGS.items()]
    assert (out["weeks_early"], out["prebuild_reason"]) == (2, "capacity")


async def test_shelf_life_is_reported_when_it_is_not_ok(client, db, enabled):
    out = await _line(client, db, shelf_life_ok=False)
    assert out["reasons"] == [{"flag": "shelf_life_ok", "meaning": plan_view.INVERTED_FLAGS["shelf_life_ok"]}]


async def test_negative_net_requirement_does_not_go_below_zero(client, db, enabled):
    out = await _line(client, db, qty=Decimal("0"), demand_forecast=Decimal("100"), opening_stock=Decimal("500"))
    assert "-" not in " ".join(s["value"] or "" for s in out["steps"])


async def test_lines_without_demand_context_read_as_zero(client, db, enabled):
    out = await _line(client, db, qty=Decimal("0"), demand_forecast=None, opening_stock=None)
    assert [s["value"] for s in out["steps"]] == ["0", "0", "0", "0"]


async def test_only_the_plan_in_force_narrowed_by_what_was_given(client, db, enabled):
    await _plan_lines(db, {"material_code": "SUPERSEDED"}, default=False)
    await _plan_lines(db, {}, {"demand_month": "2026-11", "plan_week_start": date(2026, 10, 5)},
                      {"material_code": "S0093"})

    async def found(**by):
        return [(e["material_code"], e["demand_month"], e["plan_week_start"])
                for e in (await _ask(client, "plan", {**PLAN, **by}))["explained"]]
    assert await found() == [("S0102", "2026-11", "2026-10-05"), ("S0093", "2026-10", "2026-10-12"),
                             ("S0102", "2026-10", "2026-10-12")]
    assert await found(material=" s0102 ", month="2026-10") == [("S0102", "2026-10", "2026-10-12")]
    assert await found(month="2026-11") == [("S0102", "2026-11", "2026-10-05")]
    assert await found(material="SUPERSEDED") == []
    assert await found(material="", month="", week="") == await found()


async def test_twelve_lines_at_most(client, db, enabled):
    await _plan_lines(db, *({"plan_week_start": date(2026, 9, 7) + timedelta(weeks=n)} for n in range(14)))
    weeks = [e["plan_week_start"] for e in (await _ask(client, "plan", PLAN))["explained"]]
    assert len(weeks) == 12 and weeks[0] == "2026-09-07" and weeks == sorted(weeks)


async def test_a_week_narrows_the_lines(client, db, enabled):
    """ISS-0286: the week was sent as text where the column is a date, and refused."""
    await _plan_lines(db, {}, {"plan_week_start": date(2026, 10, 5)})

    async def found(week):
        return [e["plan_week_start"] for e in (await _ask(client, "plan", {**PLAN, "week": week}))["explained"]]
    assert await found(" 2026-10-12 ") == ["2026-10-12"]
    assert await found("2026-10-19") == []
    assert await found("2026-W42") == ["2026-10-12"]       # the ISO way of writing the same week
    # No such day: no such week, not an error.
    for week in ("2026-02-30", "2026-W60", "second week of October"):
        assert await found(week) == [], week


# ── producible ───────────────────────────────────────────────────────────────

PRODUCT, MID, RAW_A, RAW_B = "P1", "M1", "RAW-A", "RAW-B"


async def _recipe(db, code, *lines, version="1.0", kind="packaging", default="Y", **bom):
    """One BOM of `code`; a line is (component, quantity per unit[, unit])."""
    bom_id, pk = str(uuid.uuid4()), f"PK-{uuid.uuid4().hex[:12]}"
    await db.execute(sa.text(
        "INSERT INTO boms (id, product_material_code, bom_type, version, batch_output_qty, nc_source_pk,"
        " effective_to) VALUES (CAST(:id AS uuid), :code, :kind, :v, 1000, :pk, :upto)"),
        {"id": bom_id, "code": code, "kind": kind, "v": version, "pk": pk, "upto": bom.get("effective_to")})
    await db.execute(sa.text("INSERT INTO nc_bom VALUES (:pk, :d)"), {"pk": pk, "d": default})
    for n, (component, qty, *unit) in enumerate(lines, 1):
        await db.execute(sa.text(
            "INSERT INTO bom_lines (bom_id, line_no, component_material_code, qty_per, uom, scrap_rate,"
            " effective_to, nc_source_pk) VALUES (CAST(:b AS uuid), :n, :c, :q, :u, :scrap, :upto, :pk)"),
            {"b": bom_id, "n": n * 10, "c": component, "q": Decimal(qty), "u": (unit or ["KGM"])[0],
             "scrap": bom.get("scrap_rate", Decimal(0)), "upto": bom.get("effective_to"), "pk": f"{pk}-{n}"})
    await db.commit()


async def _lot(db, code, qty, *, hold="0", allocated="0", uom="KG", status="available", expiry=None):
    db.add(WmsInventoryLot(warehouse_id="CANADA", material_code=code, lot_no=uuid.uuid4().hex[:12],
                           qty=Decimal(qty), qty_onhold=Decimal(hold), qty_allocated=Decimal(allocated),
                           uom=uom, mapped_status=status, expiry_date=expiry, sync_batch_id="aa"))
    await db.commit()


async def _make(client, product=PRODUCT, exclude=()):
    return (await _ask(client, "producible", {"product": product, "exclude": list(exclude)}))["result"]


@pytest.fixture
async def two_level(db):
    """P1 needs 2 M1; M1 needs 3 RAW-A and 1 RAW-B. So one P1 needs 6 RAW-A."""
    await _recipe(db, PRODUCT, (MID, "2"))
    await _recipe(db, MID, (RAW_A, "3"), (RAW_B, "1"), kind="milling")
    await _lot(db, RAW_A, "600")
    await _lot(db, RAW_B, "500")
    return db


def test_the_two_sides_name_the_same_units_differently():
    assert pv._canon_unit("EA") == pv._canon_unit("PIECES") == "EA"
    assert pv._canon_unit("KGM") == pv._canon_unit("KG") == "KG"
    assert pv._canon_unit("LTR") == pv._canon_unit("L") == "L"


def test_genuinely_different_units_do_not_collapse():
    assert pv._canon_unit("KG") != pv._canon_unit("L")
    assert pv._canon_unit("EA") != pv._canon_unit("KG")


def test_an_unknown_unit_is_not_guessed():
    assert pv._canon_unit("FURLONG") is None
    assert pv._canon_unit(None) is None
    assert pv._canon_unit("") is None


def test_today_is_the_shared_packages():
    from uniops_assistant_query import plant_time
    assert pv.plant_today is plant_time.plant_today


async def test_the_whole_answer_exploded_through_sub_recipes(client, enabled, two_level):
    """600 RAW-A / 6 = 100. 500 RAW-B / 2 = 250. The answer is 100."""
    r = await _make(client)
    assert "mrp-api's own definition" in r.pop("basis")
    via = f"{PRODUCT} → {MID}"
    assert r == {
        "product": PRODUCT, "can_make": "100", "limited_by": [RAW_A], "levels_deep": 2,
        "sub_recipes_expanded": [MID], "excluded": [], "could_not_compute": [],
        "materials": [
            {"material_code": RAW_A, "needed_per_unit": "6", "recipe_uom": "KGM", "available": "600.0000",
             "stock_uom": "KG", "stock_lots": 1, "supports_units": "100", "is_the_constraint": True,
             "reached_via": via, "problem": None},
            {"material_code": RAW_B, "needed_per_unit": "2", "recipe_uom": "KGM", "available": "500.0000",
             "stock_uom": "KG", "stock_lots": 1, "supports_units": "250", "is_the_constraint": False,
             "reached_via": via, "problem": None}]}


async def test_at_the_columns_real_scale_quantities_are_still_text(client, enabled, two_level):
    await two_level.execute(sa.text("ALTER TABLE bom_lines ALTER COLUMN qty_per TYPE numeric(24, 10)"))
    await two_level.commit()
    r = await _make(client)
    assert r["can_make"] == "100"
    assert all(isinstance(m["needed_per_unit"], str) for m in r["materials"])
    assert [Decimal(m["needed_per_unit"]) for m in r["materials"]] == [6, 2]


async def test_excluding_a_material_drops_what_is_only_under_it(client, enabled, two_level):
    for said in (MID, " m1 "):
        r = await _make(client, exclude=[said])
        assert r["excluded"] == [MID]
        assert r["materials"] == []
        assert r["can_make"] is None


async def test_on_hold_stock_does_not_count(client, db, enabled):
    await _recipe(db, PRODUCT, (RAW_A, "1"))
    await _lot(db, RAW_A, "50", hold="20")
    await _lot(db, RAW_A, "999", status="hold")
    assert (await _make(client))["can_make"] == "30"


async def test_allocated_stock_does_count(client, db, enabled):
    await _recipe(db, PRODUCT, (RAW_A, "1"))
    await _lot(db, RAW_A, "40", allocated="35")
    assert (await _make(client))["can_make"] == "40"


async def test_stock_that_exists_but_cannot_be_used_says_so(client, db, enabled):
    await _recipe(db, PRODUCT, (RAW_A, "1"), (RAW_B, "1"))
    await _lot(db, RAW_A, "999", expiry=date(2000, 1, 1))
    r = await _make(client)
    rows = {m["material_code"]: m for m in r["materials"]}
    assert r["can_make"] == "0"
    assert "none of it is usable" in rows[RAW_A]["problem"]
    assert "no stock records at all" in rows[RAW_B]["problem"]


async def test_a_lot_expires_by_the_plants_date(client, db, enabled, monkeypatch):
    """22:00 in Toronto is already tomorrow in UTC; the lot of today still counts."""
    from uniops_assistant_query import plant_time
    night = datetime(2026, 11, 25, 3, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(pv, "plant_today", lambda: plant_time.plant_today(night))
    await _recipe(db, PRODUCT, (RAW_A, "1"))
    await _lot(db, RAW_A, "7", expiry=date(2026, 11, 24))
    await _lot(db, RAW_A, "900", expiry=date(2026, 11, 23))
    assert (await _make(client))["can_make"] == "7"


async def test_mismatched_units_are_refused_not_divided(client, db, enabled):
    await _recipe(db, PRODUCT, (RAW_A, "1", "LTR"))
    await _lot(db, RAW_A, "500")
    r = await _make(client)
    assert r["can_make"] is None
    assert r["could_not_compute"] == [RAW_A]
    assert "cannot compare" in r["materials"][0]["problem"]


async def test_a_material_reached_twice_has_its_needs_added(client, db, enabled):
    await _recipe(db, PRODUCT, (RAW_A, "1"), (MID, "1"))
    await _recipe(db, MID, (RAW_A, "4"), kind="milling")
    await _lot(db, RAW_A, "100")
    r = await _make(client)
    # 1 direct + (1 x 4) through M1 = 5 per unit; 100 / 5 = 20.
    assert r["materials"][0]["needed_per_unit"] == "5"
    assert r["can_make"] == "20"


async def test_a_product_with_two_default_recipes_is_refused(client, db, enabled):
    for version in ("1.1", "1.2"):
        await _recipe(db, PRODUCT, (RAW_A, "1"), version=version, kind="milling")
    assert await _ask(client, "producible", MAKE) == {
        "ambiguous": {"product": PRODUCT, "options": ["milling/1.1", "milling/1.2"]}}


async def test_an_ambiguous_sub_recipe_is_named_not_chosen(client, db, enabled):
    await _recipe(db, PRODUCT, (MID, "1"))
    for version in ("1.1", "1.2"):
        await _recipe(db, MID, (RAW_A, "1"), version=version, kind="milling")
    await _lot(db, RAW_A, "10")
    (m,) = (await _make(client))["materials"]
    assert m["material_code"] == MID


async def test_only_the_nc_default_counts_whatever_its_dates_and_scrap(client, db, enabled):
    """Today's rule: hbdefault = 'Y' alone. No date filter, no scrap."""
    await _recipe(db, PRODUCT, (RAW_A, "2"), version="1.0", effective_to=date(2001, 1, 1),
                  scrap_rate=Decimal("0.5"))
    await _recipe(db, PRODUCT, (RAW_B, "1"), version="9.0", default="N")
    await _lot(db, RAW_A, "100")
    r = await _make(client)
    assert [m["material_code"] for m in r["materials"]] == [RAW_A]
    assert r["can_make"] == "50"


async def test_a_recipe_that_loops_does_not_hang(client, db, enabled):
    await _recipe(db, PRODUCT, (MID, "1"))
    await _recipe(db, MID, (PRODUCT, "1"), kind="milling")
    leaves, _, _ = await pv.explode(db, PRODUCT)
    assert any("loops back" in (c.problem or "") for c in leaves)
    assert (await _make(client))["can_make"] == "0"


async def test_no_recipe_is_none_not_zero(client, db, enabled):
    assert await _ask(client, "producible", {"product": "NOT-A-PRODUCT", "exclude": []}) == {"result": None}


async def test_no_product_says_so(client, db, enabled):
    assert await _ask(client, "producible", {"product": "", "exclude": []}) == {"no_product": True}