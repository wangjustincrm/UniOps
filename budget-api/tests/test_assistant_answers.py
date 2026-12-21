"""POST /assistant-data/answer/{name} at budget-api (assistant split step 3.7).

Off by default, safe for any signed-in user, and the same names, arguments and
keys epms-api answered with. Row scope: the Budget Dashboard's rule
(app/core/budget_scope.py), as in test_assistant_data.py; the gate stays the
budget entities' own keys.
"""
import uuid
from decimal import Decimal

import httpx
import pytest
import sqlalchemy as sa

from app.core.config import settings
from app.models.catalog import BudgetAccount, BudgetL1
from app.models.ledger import BudgetLedger
from app.models.plan import BudgetPlan, BudgetPlanLine
from app.services import assistant_answers, finance_client, report_lineage
from tests.conftest import _token

YEAR = 2099
URL = "/api/v1/assistant-data/answer/"
ALL = ["A0", "A1", "B1", "C1", "D1"]
# One figure per cost centre, so no sum of some can be mistaken for another's.
JAN = {"A0": 100, "A1": 200, "B1": 400, "C1": 800, "D1": 1600}
DEC = 10                                     # on every plan, in December
SPENT = {"A0": "1.00", "A1": "2.00", "B1": "4.00", "C1": "8.00", "D1": "16.00"}

NOTHING_VISIBLE = (
    "No active cost centre is in this person's budget scope: their own department "
    "(their account may have none on it), any department they direct and, for the "
    "OPM, the departments routed to the OPM. That is the reason for the empty "
    "answer — not that there are no budgets.")
SCOPED = (
    "the active cost centres of this person's own department, of any department they "
    "direct and, for the OPM, of the departments routed to the OPM")
REFUSED = {"allowed": False, "why": "Seeing budget figures needs budget or finance access."}


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "ASSISTANT_ANSWERS_ENABLED", True)


@pytest.fixture
async def world(db_session):
    db = db_session
    await db.execute(sa.text(
        "CREATE TABLE IF NOT EXISTS permission_defs (key varchar(64) PRIMARY KEY,"
        " module varchar(20) NOT NULL DEFAULT 'finance', label varchar(120) NOT NULL DEFAULT '',"
        " sort integer NOT NULL DEFAULT 0)"))
    for key in ("finance.budget.view_all", "finance.budget.view_dept", "view_finance"):
        await db.execute(sa.text("INSERT INTO permission_defs (key) VALUES (:k) ON CONFLICT DO NOTHING"),
                         {"k": key})
    await db.execute(sa.text(
        "INSERT INTO role_permissions (role_code, permission_key) VALUES ('gl_reader', 'view_finance')"))

    dept = {k: uuid.uuid4() for k in "ABCD"}
    cc = {"A1": ("A", True), "A0": ("A", False), "B1": ("B", True), "C1": ("C", True), "D1": ("D", True)}
    cc_ids = {code: uuid.uuid4() for code in cc}
    for code, (d, active) in cc.items():
        await db.execute(sa.text(
            "INSERT INTO cost_centers (id, code, name, department_id, is_active) "
            "VALUES (:id, :code, :name, :d, :a)"),
            {"id": cc_ids[code], "code": f"AD-{code}", "name": f"Name {code}", "d": dept[d], "a": active})

    people = (("manager", "dept_manager", "A"), ("director", "dept_manager", "A"),
              ("opm", "dept_manager", "A"), ("finance", "finance_manager", "A"),
              ("admin", "system_admin", None), ("no_budget", "hr", "A"),
              ("gl_reader", "gl_reader", "A"), ("no_department", "requester", None))
    users = {}
    for name, role, d in people:
        users[name] = uuid.uuid4()
        await db.execute(sa.text(
            "INSERT INTO users (id, department_id, role, is_active) VALUES (:id, :d, :r, true)"),
            {"id": users[name], "d": dept[d] if d else None, "r": role})
    await db.execute(sa.text("INSERT INTO user_roles (user_id, role_code) VALUES (:u, 'opm')"),
                     {"u": users["opm"]})
    await db.execute(sa.text(
        "INSERT INTO approval_dept_routing (dept_id, director_user_id, gm_or_opm) VALUES "
        "(:b, NULL, 'opm'), (:c, NULL, 'gm'), (:d, :dir, 'gm')"),
        {"b": dept["B"], "c": dept["C"], "d": dept["D"], "dir": users["director"]})

    l1 = BudgetL1(code="AD-L1", name="Assistant data L1", sort_order=0)
    db.add(l1)
    await db.flush()
    acct = BudgetAccount(code="AD-ACC", name="Assistant data account", l1_id=l1.id, sort_order=0)
    db.add(acct)
    await db.flush()
    for code, cid in cc_ids.items():
        plan = BudgetPlan(cost_center_id=cid, fiscal_year=YEAR, status="approved",
                          is_current=True, version=2, created_by=uuid.uuid4())
        # Neither counts: the version it replaced, and a draft for another year.
        superseded = BudgetPlan(cost_center_id=cid, fiscal_year=YEAR, status="approved",
                                is_current=False, version=1, created_by=uuid.uuid4())
        draft = BudgetPlan(cost_center_id=cid, fiscal_year=YEAR - 1, status="draft",
                           is_current=True, version=1, created_by=uuid.uuid4())
        db.add_all([plan, superseded, draft])
        await db.flush()
        db.add_all([
            BudgetPlanLine(plan_id=plan.id, account_id=acct.id, month=1, amount=Decimal(JAN[code])),
            BudgetPlanLine(plan_id=plan.id, account_id=acct.id, month=12, amount=Decimal(DEC)),
            BudgetPlanLine(plan_id=superseded.id, account_id=acct.id, month=1, amount=Decimal("9999")),
            BudgetPlanLine(plan_id=draft.id, account_id=acct.id, month=1, amount=Decimal("9999")),
            # What the ledger fallback would report as spent, and what is committed.
            BudgetLedger(source_service="budget", source_doc_type="plan", source_doc_id=uuid.uuid4(),
                         operation="opening", cost_center_id=cid, account_id=acct.id,
                         fiscal_year=YEAR, month=1, amount=Decimal("77")),
            BudgetLedger(source_service="epms", source_doc_type="pr", source_doc_id=uuid.uuid4(),
                         operation="commit", cost_center_id=cid, account_id=acct.id,
                         fiscal_year=YEAR, month=1, amount=Decimal("5")),
        ])
    await db.commit()
    out = {name: _token(users[name], role) for name, role, _ in people}
    return {"token": out, "cc": cc_ids, "account": acct.id, "dept": dept}


@pytest.fixture
def finance(monkeypatch, world):
    """finance-api, answering for every cost centre whoever asks: what a scoped
    caller gets may not rest on finance-api clamping it."""
    asked = []

    async def actuals(**kw):
        asked.append(("actuals", kw))
        return {"cost_centers": [
                    {"cost_center_id": str(world["cc"][c]), "cost_center_code": f"AD-{c}",
                     "cost_center_name": f"Name {c}", "actual": SPENT[c]} for c in ALL],
                "dropped": {"no_cost_center": {"lines": 3, "amount": "12.00"}},
                "dropped_means": "what is not in it"}

    async def one(**kw):
        asked.append(("balance", kw))
        return {cid: Decimal(SPENT[c]) for c, cid in world["cc"].items()}[kw["cost_center_id"]]

    async def lineage(**kw):
        asked.append(("lineage", kw))
        return {"figure": "nc_posted", "label": "NC posted"}

    async def cc_map(**kw):
        asked.append(("map", kw))
        rows = [{"account_code": a, "dept_code": d, "nc_cc_code": n, "uniops_cc_code": u}
                for a, d, n, u in (("6602", "0100", "ALL", "GA-0100"), ("6601", "0107", "S03", "SELL-0107-S03"),
                                   ("6601", "0102", "ALL", "SELL-0102"))]
        return {"rows": rows, "truncated": False, "denied": False}

    monkeypatch.setattr(finance_client, "nc_actuals_by_cost_center", actuals)
    monkeypatch.setattr(finance_client, "nc_actual_for_budget_check", one)
    monkeypatch.setattr(finance_client, "budget_actual_lineage", lineage)
    monkeypatch.setattr(finance_client, "nc_cost_center_map", cc_map)
    return asked


async def _post(client, world, who, name, **body):
    return await client.post(URL + name, headers={"Authorization": f"Bearer {world['token'][who]}"}, json=body)


async def _ask(client, world, who, name, **body):
    r = await _post(client, world, who, name, **body)
    assert r.status_code == 200, r.text
    return r.json()


async def _variance(client, world, who, through_month=8):
    return await _ask(client, world, who, "budget_variance", fiscal_year=YEAR, through_month=through_month)


async def _balance(client, world, who, cost_center="AD-A1", account_code="AD-ACC", fiscal_year=YEAR):
    return await _ask(client, world, who, "account_balance", fiscal_year=fiscal_year,
                      cost_center=cost_center, account_code=account_code)


def _unavailable(monkeypatch, name):
    async def gone(**_):
        return None
    monkeypatch.setattr(finance_client, name, gone)


async def _grants(db, role, *keys):
    await db.execute(sa.text("DELETE FROM role_permissions WHERE role_code = :r"), {"r": role})
    for k in keys:
        await db.execute(sa.text("INSERT INTO role_permissions (role_code, permission_key) VALUES (:r, :k)"),
                         {"r": role, "k": k})
    await db.commit()


def _strings(value):
    """Every leaf of a reply, as text."""
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return [str(value)]


# ── What exists ──────────────────────────────────────────────────────────────

def test_what_is_served_and_remote():
    assert {n: f.remote for n, f in assistant_answers.ANSWERS.served.items()} == {
        "budget_variance": True, "account_balance": True, "report_lineage": True}


def test_off_by_default():
    assert type(settings).model_fields["ASSISTANT_ANSWERS_ENABLED"].default is False


BODIES = {"budget_variance": {"fiscal_year": YEAR, "through_month": 8},
          "account_balance": {"fiscal_year": YEAR, "cost_center": "AD-A1", "account_code": "AD-ACC"},
          "report_lineage": {"report": "budget_plan_vs_actual"}}


@pytest.mark.parametrize("name", list(BODIES))
async def test_off_it_is_not_there(client, world, finance, name):
    assert settings.ASSISTANT_ANSWERS_ENABLED is False
    assert (await _post(client, world, "admin", name, **BODIES[name])).status_code == 404


@pytest.mark.parametrize("name", list(BODIES))
async def test_needs_an_access_token(client, world, finance, enabled, name):
    assert (await client.post(URL + name, json=BODIES[name])).status_code in (401, 403)
    r = await client.post(URL + name, json=BODIES[name], headers={"Authorization": "Bearer nonsense"})
    assert r.status_code == 401
    assert finance == []


@pytest.mark.parametrize("name", ["nope", "_budget_variance", "build", "plan", "__class__"])
async def test_an_unknown_name_is_a_404(client, world, enabled, name):
    assert (await _post(client, world, "admin", name)).status_code == 404


async def test_what_is_not_remote_is_a_404(client, world, enabled, monkeypatch):
    async def local(c):
        return {"here": True}
    monkeypatch.setattr(assistant_answers.ANSWERS, "served", {})
    assistant_answers.ANSWERS.serves("local")(local)
    assert (await _post(client, world, "admin", "local")).status_code == 404


@pytest.mark.parametrize("name", list(BODIES))
@pytest.mark.parametrize("extra", ["scope", "user", "user_id", "db", "token", "c"])
async def test_who_is_asking_is_never_the_request(client, world, finance, enabled, name, extra):
    r = await _post(client, world, "no_budget", name, **BODIES[name],
                    **{extra: {"perms": {"finance.budget.view_all": True}}})
    assert r.status_code == 422
    assert finance == []


@pytest.mark.parametrize("name,body", [
    ("budget_variance", {}), ("budget_variance", {"fiscal_year": YEAR}),
    ("budget_variance", {"fiscal_year": "next", "through_month": 8}),
    ("budget_variance", {"fiscal_year": YEAR, "through_month": None}),
    ("budget_variance", {"fiscal_year": YEAR, "through_month": 8.5}),
    ("budget_variance", {"fiscal_year": 2 ** 40, "through_month": 8}),
    ("budget_variance", {"fiscal_year": -1, "through_month": 8}),
    ("budget_variance", {"fiscal_year": YEAR, "through_month": 100}),
    ("account_balance", {"fiscal_year": YEAR, "cost_center": "AD-A1"}),
    ("account_balance", {"fiscal_year": YEAR, "cost_center": 5, "account_code": "AD-ACC"}),
    ("account_balance", {"fiscal_year": YEAR, "cost_center": ["AD-A1"], "account_code": "AD-ACC"}),
    ("account_balance", {"fiscal_year": YEAR, "cost_center": "x" * 4001, "account_code": "AD-ACC"}),
    ("account_balance", {"fiscal_year": YEAR, "cost_center": "AD-A1", "account_code": "x" * 4001}),
    ("report_lineage", {}), ("report_lineage", {"report": "another_report"}),
    ("report_lineage", {"report": "../config"}), ("report_lineage", {"report": None}),
])
async def test_wrong_arguments_are_refused_not_a_500(client, world, finance, enabled, name, body):
    assert (await _post(client, world, "admin", name, **body)).status_code == 422
    assert finance == []


# ── budget_variance ──────────────────────────────────────────────────────────

EXPECTED = {
    "manager": ["A1"],                 # own department, active cost centres only
    "director": ["A1", "D1"],          # + the department they direct
    "opm": ["A1", "B1"],               # + every OPM-routed department
    "finance": ALL,                    # view_all
    "admin": ALL,
}


@pytest.mark.parametrize("who", list(EXPECTED))
async def test_variance_rows_and_totals_are_the_callers_own(client, world, finance, enabled, who):
    mine = EXPECTED[who]
    out = await _variance(client, world, who)
    assert [r["cost_center_code"] for r in out["rows"]] == [f"AD-{c}" for c in mine]
    for c, row in zip(mine, out["rows"]):
        annual, spent = Decimal(JAN[c] + DEC), Decimal(SPENT[c])
        assert row["cost_center_name"] == f"Name {c}"
        assert row["annual_plan"] == f"{annual:.2f}"
        assert row["plan_to_date"] == f"{JAN[c]}.00"
        assert row["actual_to_date"] == SPENT[c]
        assert row["variance_vs_annual"] == f"{annual - spent:.2f}"
        assert row["variance_vs_plan_to_date"] == f"{JAN[c] - spent:.2f}"
    plan = Decimal(sum(JAN[c] + DEC for c in mine))
    spent = sum(Decimal(SPENT[c]) for c in mine)
    assert out["totals"] == {
        "annual_plan": f"{plan:.2f}", "plan_to_date": f"{sum(JAN[c] for c in mine)}.00",
        "actual_to_date": f"{spent:.2f}", "variance_vs_annual": f"{plan - spent:.2f}",
        "variance_pct_vs_annual": str(((plan - spent) / plan * 100).quantize(Decimal("0.1")))}
    assert out["scope_was"] == ("every cost centre" if mine == ALL else SCOPED)
    # Nobody else's code or name anywhere in the reply.
    said = " ".join(_strings(out))
    for c in set(ALL) - set(mine):
        assert f"AD-{c}" not in said and f"Name {c}" not in said and str(world["cc"][c]) not in said


async def test_variance_asks_finance_as_the_caller(client, world, finance, enabled):
    await _variance(client, world, "manager")
    assert finance == [("actuals", {"bearer_token": world["token"]["manager"], "fiscal_year": YEAR,
                                    "through_month": 8, "include_unposted": True})]


async def test_variance_keys_are_the_ones_the_chat_reads(client, world, finance, enabled):
    out = await _variance(client, world, "manager")
    assert set(out) == {"allowed", "fiscal_year", "through_month", "currency", "rows", "totals", "scope_was",
                        "not_in_the_actual", "not_in_the_actual_means", "how_it_was_worked_out"}
    assert set(out["rows"][0]) == {
        "cost_center_code", "cost_center_name", "annual_plan", "plan_to_date", "actual_to_date",
        "variance_vs_annual", "variance_pct_vs_annual", "variance_vs_plan_to_date",
        "variance_pct_vs_plan_to_date", "no_approved_plan"}
    assert out["allowed"] is True and out["currency"] == "CAD" and out["through_month"] == 8
    assert out["not_in_the_actual"] == {"no_cost_center": {"lines": 3, "amount": "12.00"}}
    assert out["not_in_the_actual_means"] == "what is not in it"
    assert "not yet tallied" in out["how_it_was_worked_out"] and "1 to 8" in out["how_it_was_worked_out"]


async def test_variance_money_is_text(client, world, finance, enabled):
    out = await _variance(client, world, "finance")
    for row in [*out["rows"], out["totals"]]:
        for key, value in row.items():
            if key not in ("cost_center_code", "cost_center_name", "no_approved_plan"):
                assert isinstance(value, str), (key, value)


async def test_spending_without_an_approved_plan_is_not_under_budget(client, world, finance, enabled):
    # Last year has drafts only, so there is no plan anywhere.
    out = await _ask(client, world, "manager", "budget_variance", fiscal_year=YEAR - 1, through_month=12)
    [row] = out["rows"]
    assert row["no_approved_plan"] is True and row["annual_plan"] == "0.00"
    assert row["variance_pct_vs_annual"] is None and row["actual_to_date"] == SPENT["A1"]


async def test_variance_of_a_plan_with_nothing_spent(client, world, finance, enabled, monkeypatch):
    async def nothing(**_):
        return {"cost_centers": [], "dropped": {}}
    monkeypatch.setattr(finance_client, "nc_actuals_by_cost_center", nothing)
    [row] = (await _variance(client, world, "manager"))["rows"]
    assert (row["cost_center_code"], row["cost_center_name"]) == ("AD-A1", "Name A1")
    assert row["actual_to_date"] == "0.00" and row["annual_plan"] == "210.00"


async def test_with_no_cost_centre_in_scope_it_says_why_and_asks_nobody(client, world, finance, enabled):
    out = await _variance(client, world, "no_department")
    assert out == {"allowed": True, "fiscal_year": YEAR, "through_month": 8, "rows": [],
                   "nothing_visible": NOTHING_VISIBLE}
    assert finance == []


@pytest.mark.parametrize("who", ["no_budget", "gl_reader"])
async def test_without_a_budget_key_there_are_no_figures(client, world, finance, enabled, who):
    assert await _variance(client, world, who) == REFUSED
    assert await _balance(client, world, who) == REFUSED
    assert finance == []


async def test_the_gate_stays_the_keys_even_for_system_admin(client, world, finance, enabled, db_session):
    """As today: no system_admin shortcut at the gate. Past it, the dashboard's
    rule (resolve_budget_scope) admits system_admin to everything."""
    await _grants(db_session, "system_admin")
    assert await _variance(client, world, "admin") == REFUSED
    assert await _balance(client, world, "admin", "AD-C1") == REFUSED
    await _grants(db_session, "system_admin", "finance.budget.view_dept")
    out = await _variance(client, world, "admin")
    assert [r["cost_center_code"] for r in out["rows"]] == [f"AD-{c}" for c in ALL]
    assert (await _balance(client, world, "admin", "AD-C1"))["found"] is True


async def test_an_additional_role_counts(client, world, finance, enabled, db_session):
    await db_session.execute(sa.text(
        "INSERT INTO user_roles (user_id, role_code) SELECT id, 'auditor' FROM users WHERE role = 'hr'"))
    await db_session.commit()
    assert len((await _variance(client, world, "no_budget"))["rows"]) == len(ALL)


async def test_a_scope_that_cannot_be_resolved_shows_nothing(client, world, finance, enabled, db_session):
    await db_session.execute(sa.text("ALTER TABLE approval_dept_routing RENAME TO gone"))
    await db_session.commit()
    out = await _variance(client, world, "director")
    assert out["rows"] == [] and out["nothing_visible"]
    await db_session.rollback()
    assert (await _balance(client, world, "director"))["found"] is False
    assert finance == []


async def test_an_unreachable_actual_is_not_answered_with_the_plan(client, world, finance, enabled, monkeypatch):
    _unavailable(monkeypatch, "nc_actuals_by_cost_center")
    out = await _variance(client, world, "finance")
    assert set(out) == {"allowed", "fiscal_year", "through_month", "rows", "actual_unavailable"}
    assert out["allowed"] is True and out["rows"] == []
    assert out["actual_unavailable"].startswith("finance-api could not be reached")


# ── account_balance ──────────────────────────────────────────────────────────

async def test_balance_is_the_widgets_figure(client, world, finance, enabled):
    out = await _balance(client, world, "manager")
    assert {k: v for k, v in out.items() if k != "how_it_was_worked_out"} == {
        "allowed": True, "found": True, "fiscal_year": YEAR, "cost_center_code": "AD-A1",
        "cost_center_name": "Name A1", "account_code": "AD-ACC", "currency": "CAD",
        # 210 planned, 5 committed, 2 spent — not the ledger's 77.
        "annual_budget": "210.00", "committed": "5.00", "actual_spent": "2.00",
        "available": "203.00", "over_budget_by": None}
    assert "not yet tallied" in out["how_it_was_worked_out"].replace("\n", " ")
    assert finance == [("balance", {"bearer_token": world["token"]["manager"], "fiscal_year": YEAR,
                                    "cost_center_id": world["cc"]["A1"], "account_id": world["account"]})]


async def test_balance_is_what_the_balance_endpoint_says(client, world, finance, enabled):
    """The PR form's widget and the over-budget check read /balance."""
    r = await client.get("/api/v1/balance", headers={"Authorization": f"Bearer {world['token']['manager']}"},
                         params={"cost_center_id": str(world["cc"]["A1"]), "fiscal_year": YEAR,
                                 "account_code": "AD-ACC"})
    assert r.status_code == 200, r.text
    out = await _balance(client, world, "manager")
    for key in ("annual_budget", "committed", "actual_spent", "available"):
        assert Decimal(str(r.json()[key])) == Decimal(out[key]), key


async def test_over_budget_by(client, world, finance, enabled, monkeypatch):
    async def much(**_):
        return Decimal("300.5")
    monkeypatch.setattr(finance_client, "nc_actual_for_budget_check", much)
    out = await _balance(client, world, "manager")
    assert out["available"] == "-95.50" and out["over_budget_by"] == "95.50"


@pytest.mark.parametrize("typed", ["AD-A1", "ad-a1", " Name A1 ", "NAME A1"])
async def test_a_cost_centre_by_code_or_name(client, world, finance, enabled, typed):
    out = await _balance(client, world, "manager", typed, " AD-ACC ")
    assert out["cost_center_code"] == "AD-A1" and out["available"] == "203.00"


@pytest.mark.parametrize("who,cost_centre,found", [
    ("manager", "A1", True), ("manager", "A0", False), ("manager", "B1", False), ("manager", "D1", False),
    ("director", "D1", True), ("director", "B1", False), ("opm", "B1", True), ("opm", "C1", False),
    ("opm", "D1", False), ("no_department", "A1", False), ("finance", "C1", True), ("finance", "A0", True),
    ("admin", "C1", True),
])
async def test_balance_only_for_a_cost_centre_in_scope(client, world, finance, enabled, who, cost_centre, found):
    out = await _balance(client, world, who, f"AD-{cost_centre}")
    if found:
        assert out["found"] is True and out["annual_budget"] == f"{JAN[cost_centre] + DEC}.00"
        return
    # Word for word what a cost centre that does not exist gets, and nobody is asked.
    unknown = await _balance(client, world, who, "AD-NOPE")
    assert out == {"allowed": True, "found": False, "cost_center": f"AD-{cost_centre}",
                   "account_code": "AD-ACC", "fiscal_year": YEAR}
    assert unknown == {**out, "cost_center": "AD-NOPE"}
    assert finance == []


async def test_a_cost_centre_out_of_scope_does_not_hide_one_of_the_same_name(
        client, world, finance, enabled, db_session):
    for code, d, active in (("AD-00", "A", False), ("AD-01", "C", True), ("AD-Z9", "C", True)):
        await db_session.execute(sa.text(
            "INSERT INTO cost_centers (id, code, name, department_id, is_active) "
            "VALUES (:id, :c, 'Name A1', :d, :a)"),
            {"id": uuid.uuid4(), "c": code, "d": world["dept"][d], "a": active})
    await db_session.commit()
    out = await _balance(client, world, "manager", "Name A1")
    assert out["found"] is True and out["cost_center_code"] == "AD-A1"


async def test_without_finance_the_balance_is_what_the_balance_endpoint_falls_back_to(
        client, world, finance, enabled, monkeypatch):
    """The figure the PR form shows at that moment: the ledger's opening import (77)."""
    _unavailable(monkeypatch, "nc_actual_for_budget_check")
    out = await _balance(client, world, "manager")
    assert (out["annual_budget"], out["committed"], out["actual_spent"], out["available"]) == (
        "210.00", "5.00", "77.00", "128.00")


@pytest.mark.parametrize("kw", [{"account_code": "AD-NOPE"}, {"fiscal_year": 2019}])
async def test_balance_unavailable(client, world, finance, enabled, kw):
    out = await _balance(client, world, "manager", **kw)
    assert out == {"allowed": True, "found": True, "cost_center_code": "AD-A1", "cost_center_name": "Name A1",
                   "account_code": kw.get("account_code", "AD-ACC"), "fiscal_year": kw.get("fiscal_year", YEAR),
                   "balance_unavailable": (
                       "The budget service could not answer for this cost centre and account "
                       "(unreachable, or the account has no budget there).")}


# ── report_lineage ───────────────────────────────────────────────────────────

REPORT = {"report": "budget_plan_vs_actual"}


@pytest.mark.parametrize("who", ["no_budget", "no_department", "gl_reader", "manager", "finance", "admin"])
async def test_the_explanation_is_for_everyone_signed_in(client, world, finance, enabled, who):
    out = await _ask(client, world, who, "report_lineage", **REPORT)
    assert set(out) == {
        "report", "label", "where_it_lives", "what_it_is", "why_these_figures", "which_one_is_the_truth",
        "figures", "no_longer_shown", "cost_centre_mapping", "notes", "when_a_cell_looks_wrong",
        "who_maintains_it", "unavailable", "sources_are"}
    assert out["report"] == "budget_plan_vs_actual" and out["label"] == "Monthly Plan vs Actual"
    # What the screen shows, in its order; the retired figure is explained, not shown.
    assert [f["figure"] for f in out["figures"]] == ["plan", "nc_posted"]
    [gone] = out["no_longer_shown"]
    assert gone["figure"] == "actual_docs" and gone["still_shown"] is False
    assert gone["removed"] == "2026-09-17" and gone["why_it_went"]
    assert gone["what_it_was"]["label"] == "actual (docs)"
    assert out["unavailable"] == [] and out["notes"] and out["what_it_is"]
    assert ("lineage", {"bearer_token": world["token"][who]}) in finance


@pytest.mark.parametrize("who", ["manager", "no_department", "finance", "gl_reader"])
async def test_the_rules_with_any_of_the_three_keys(client, world, finance, enabled, who):
    mapping = (await _ask(client, world, who, "report_lineage", **REPORT))["cost_centre_mapping"]
    assert set(mapping) == {"available", "count", "wildcard", "rules"}
    assert mapping["available"] is True and mapping["count"] == 3 and "ALL" in mapping["wildcard"]
    assert mapping["rules"] == [
        {"expense_account": "6601", "nc_department": "0102", "nc_cost_centre": "ALL",
         "uniops_cost_centre": "SELL-0102"},
        {"expense_account": "6601", "nc_department": "0107", "nc_cost_centre": "S03",
         "uniops_cost_centre": "SELL-0107-S03"},
        {"expense_account": "6602", "nc_department": "0100", "nc_cost_centre": "ALL",
         "uniops_cost_centre": "GA-0100"}]
    assert ("map", {"bearer_token": world["token"][who]}) in finance


NO_ACCESS = {"available": False, "why": (
    "Listing the rules needs budget or finance access. How the mapping works is not "
    "restricted; which cost centre each department maps to is.")}


async def test_without_a_key_the_rules_are_withheld_and_not_asked_for(client, world, finance, enabled):
    out = await _ask(client, world, "no_budget", "report_lineage", **REPORT)
    assert out["cost_centre_mapping"] == NO_ACCESS
    assert "SELL-" not in " ".join(_strings(out)) and "map" not in [a for a, _ in finance]


async def test_finances_own_refusal_stands(client, world, finance, enabled, monkeypatch):
    async def denied(**_):
        return {"rows": [], "truncated": False, "denied": True}
    monkeypatch.setattr(finance_client, "nc_cost_center_map", denied)
    out = await _ask(client, world, "manager", "report_lineage", **REPORT)
    assert out["cost_centre_mapping"] == NO_ACCESS and out["unavailable"] == []


async def test_an_unreachable_finance_is_named_not_remembered(client, world, finance, enabled, monkeypatch):
    _unavailable(monkeypatch, "budget_actual_lineage")
    _unavailable(monkeypatch, "nc_cost_center_map")
    out = await _ask(client, world, "manager", "report_lineage", **REPORT)
    assert [f["figure"] for f in out["figures"]] == ["plan"]
    assert out["unavailable"] == ["the NC posted figure, owned by finance-api",
                                  "the cost-centre mapping rules, owned by finance-api"]
    assert out["cost_centre_mapping"] == {
        "available": False, "why": "The mapping rules could not be read from finance-api just now."}
    assert out["what_it_is"] and out["why_these_figures"]
    # Someone who may not see the rules is told that, not that they are unreadable.
    out = await _ask(client, world, "no_budget", "report_lineage", **REPORT)
    assert out["cost_centre_mapping"] == NO_ACCESS
    assert out["unavailable"] == ["the NC posted figure, owned by finance-api"]


async def test_a_list_of_rules_cut_short_is_not_given(client, world, finance, enabled, monkeypatch):
    async def many(**_):
        return {"rows": [dict.fromkeys(("account_code", "dept_code", "nc_cc_code", "uniops_cc_code"), "x")],
                "truncated": True, "denied": False}
    monkeypatch.setattr(finance_client, "nc_cost_center_map", many)
    out = await _ask(client, world, "finance", "report_lineage", **REPORT)
    assert out["cost_centre_mapping"]["available"] is False and "rules" not in out["cost_centre_mapping"]
    assert len(out["unavailable"]) == 1


async def test_a_figure_nobody_reports_any_more_is_flagged(client, world, finance, enabled, monkeypatch):
    async def renamed(**_):
        return {"figure": "renamed_since", "label": "NC posted"}
    monkeypatch.setattr(finance_client, "budget_actual_lineage", renamed)
    out = await _ask(client, world, "manager", "report_lineage", **REPORT)
    assert [f["figure"] for f in out["figures"]] == ["plan"]
    assert len(out["unavailable"]) == 1 and "nc_posted" in out["unavailable"][0]


def test_the_prose_carries_only_what_no_code_can_state():
    text = str(report_lineage._load("budget_plan_vs_actual")).lower()
    for leaked in ("5101", "6601", "6602", "book_expense", "actualize"):
        assert leaked not in text, leaked
    with pytest.raises(LookupError):
        report_lineage._load("some_other_report")


# ── What goes to finance-api ─────────────────────────────────────────────────

CALLS = {
    "nc_actuals_by_cost_center": (
        {"fiscal_year": 2026, "through_month": 8}, "GET", "/finance/v1/gl/nc-actuals-by-cost-center",
        {"fiscal_year": "2026", "through_month": "8", "include_unposted": "true"}),
    "budget_actual_lineage": ({}, "GET", "/finance/v1/gl/budget-actual/lineage", {}),
    "nc_cost_center_map": ({}, "POST", "/finance/v1/assistant-data/query", {}),
}


def _transport(monkeypatch, handler):
    real = httpx.AsyncClient
    monkeypatch.setattr(finance_client.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


@pytest.mark.parametrize("name", list(CALLS))
async def test_finance_is_asked_with_the_callers_token(monkeypatch, name):
    kwargs, method, path, params = CALLS[name]
    seen = []

    def answer(request):
        seen.append(request)
        return httpx.Response(200, json={"ok": 1})
    _transport(monkeypatch, answer)
    assert await getattr(finance_client, name)(bearer_token="tok", **kwargs) == {"ok": 1}
    [request] = seen
    assert (request.method, request.url.path, dict(request.url.params)) == (method, path, params)
    assert request.headers["Authorization"] == "Bearer tok"
    if method == "POST":
        assert b"nc_cost_center_map" in request.content and b"uniops_cc_code" in request.content


@pytest.mark.parametrize("name", list(CALLS))
@pytest.mark.parametrize("failure", ["connect", "timeout", 401, 403, 404, 422, 500, 504, "not json", "not a dict"])
async def test_finance_that_does_not_answer_is_none(monkeypatch, name, failure):
    def answer(request):
        if failure == "connect":
            raise httpx.ConnectError("down", request=request)
        if failure == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if failure == "not json":
            return httpx.Response(200, text="<html>")
        if failure == "not a dict":
            return httpx.Response(200, json=[])
        return httpx.Response(failure, json={"detail": "no"})
    _transport(monkeypatch, answer)
    assert await getattr(finance_client, name)(bearer_token="tok", **CALLS[name][0]) is None
