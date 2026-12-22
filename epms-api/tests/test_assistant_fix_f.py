"""ISS-0269: "Why can't I submit this PR?" runs the PR form's own check too.

OBG-007: an over-budget PR needs a justification in the modes fm_gm_opm, fm_only
and allow. The form enforces it, the API does not — so the server's gates alone
said nothing was in the way of a PR the Submit button refuses.
"""
import uuid
from decimal import Decimal

import pytest
from jose import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.config import CompanyConfig
from app.models.cost_center import CostCenter
from app.models.department import Department
from app.models.pr import PurchaseRequest
from app.models.vendor import Vendor
from app.services import assistant_llm
from app.services.doc_preflight import field_checks_for

pytestmark = pytest.mark.asyncio

CHAT = "/api/v1/assistant/chat"
CHECK = "over_budget_justification_required"
MESSAGE = "Justification is required for over-budget PRs"


def _uid(client) -> uuid.UUID:
    token = client.headers["Authorization"].split()[1]
    return uuid.UUID(jwt.decode(token, settings.JWT_SECRET_KEY,
                                algorithms=[settings.JWT_ALGORITHM])["sub"])


def _factory(test_engine):
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture
async def set_mode(test_engine):
    """Set Budget Config's mode (None: not set at all); put back afterwards."""
    before = {}

    async def _set(mode):
        async with _factory(test_engine)() as db:
            cfg = (await db.execute(select(CompanyConfig).limit(1))).scalar_one_or_none()
            if cfg is None:
                cfg = CompanyConfig(name="Test")
                db.add(cfg)
            before.setdefault("config", dict(cfg.budget_admin_config or {}))
            bac = {k: v for k, v in (cfg.budget_admin_config or {}).items()
                   if k != "over_budget_mode"}
            cfg.budget_admin_config = bac if mode is None else {**bac, "over_budget_mode": mode}
            await db.commit()

    yield _set
    if "config" in before:
        async with _factory(test_engine)() as db:
            cfg = (await db.execute(select(CompanyConfig).limit(1))).scalar_one()
            cfg.budget_admin_config = before["config"]
            await db.commit()


@pytest.fixture(autouse=True)
def engine_and_budget(monkeypatch):
    """The engine has nothing against any PR; the budget service has no answer
    unless a test gives it one."""
    async def _engine(doc_type, doc_id, action, token):
        return {"checks": [
            {"id": "status_allows_submit", "layer": "rule", "passed": True, "message": None,
             "fixable_by_user": False, "owner": None},
            {"id": "budget_hard_block", "layer": "rule", "passed": True, "message": None,
             "fixable_by_user": True, "owner": None},
            {"id": "approver_routing", "layer": "config", "passed": True, "message": None,
             "fixable_by_user": True, "owner": None}]}

    answer = {"available": None}

    async def _balance(bearer_token, cost_center_id, fiscal_year, account_id=None,
                       account_code=None):
        return None if answer["available"] is None else {"available": answer["available"]}

    monkeypatch.setattr("app.api.v1.assistant_preflight.approval_client.get_preflight", _engine)
    monkeypatch.setattr("app.crud.pr.budget_client.get_balance", _balance)
    return answer


async def _seed(test_engine, creator, *, over_budget=True, justification=None, status="draft"):
    async with _factory(test_engine)() as db:
        tag = uuid.uuid4().hex[:6]
        vendor = Vendor(code=f"V-{tag}", name="OB Vendor", category="Services",
                        contact_name="P", contact_email="p@t.test")
        dept = Department(code=f"D-{tag}", name="OB Dept")
        db.add_all([vendor, dept])
        await db.flush()
        cc = CostCenter(code=f"CC-{tag}", name="OB CC", department_id=dept.id)
        db.add(cc)
        await db.flush()
        pr = PurchaseRequest(
            number=f"PR-OB-{tag}", title="Over-budget test", type=2, status=status,
            amount=Decimal("750.00"), created_by=creator, vendor_id=vendor.id,
            budget_code="BC-1", cost_center_id=cc.id, department_id=dept.id,
            over_budget=over_budget, over_budget_justification=justification)
        db.add(pr)
        await db.commit()
        return pr.id, pr.number


async def _preflight(client, pr_id):
    r = await client.get(f"/api/v1/assistant/preflight/pr/{pr_id}")
    assert r.status_code == 200, r.text
    return r.json()


def _found(body):
    return [c for c in body["checks"] if c["id"] == CHECK]


# ── the check is there when the form would refuse ─────────────────────────────


@pytest.mark.parametrize("mode", ["fm_gm_opm", "fm_only", "allow", None])
async def test_over_budget_without_justification_cannot_be_submitted(
        test_engine, requester_client, set_mode, mode):
    await set_mode(mode)
    pr_id, _ = await _seed(test_engine, _uid(requester_client))
    body = await _preflight(requester_client, pr_id)

    assert body["allowed"] is False
    assert [c["id"] for c in body["checks"] if not c["passed"]] == [CHECK]
    check = _found(body)[0]
    assert check["message"] == MESSAGE
    assert check["fixable_by_user"] is True
    assert check["owner"] == "requester"
    assert check["fix_route"].startswith(f"/pr/{pr_id}/edit")
    # The requester's own field: listed before the engine's gates.
    assert body["checks"][0]["id"] == CHECK


@pytest.mark.parametrize("blank", ["", "   \n"])
async def test_a_blank_justification_is_none_like_on_the_form(
        test_engine, requester_client, set_mode, blank):
    await set_mode("allow")
    pr_id, _ = await _seed(test_engine, _uid(requester_client), justification=blank)
    assert _found(await _preflight(requester_client, pr_id))


async def test_a_returned_pr_is_checked_too(test_engine, requester_client, set_mode):
    await set_mode("allow")
    pr_id, _ = await _seed(test_engine, _uid(requester_client), status="returned")
    assert _found(await _preflight(requester_client, pr_id))


async def test_someone_else_is_told_it_is_the_requesters_to_fix(
        test_engine, requester_client, set_mode):
    from app.services.pr_form_checks import pr_form_checks

    await set_mode("allow")
    pr_id, _ = await _seed(test_engine, _uid(requester_client))
    async with _factory(test_engine)() as db:
        pr = await db.get(PurchaseRequest, pr_id)
        other = (await pr_form_checks(db, pr, {"sub": str(uuid.uuid4()),
                                               "role": "dept_manager"}, None))[0]
        admin = (await pr_form_checks(db, pr, {"sub": str(uuid.uuid4()),
                                               "role": "system_admin"}, None))[0]
    assert (other.fixable_by_user, other.owner, other.fix_route) == (False, "requester", None)
    # The edit endpoint lets an administrator in as well.
    assert admin.fixable_by_user is True and admin.fix_route


# ── and not there when it would not ───────────────────────────────────────────


@pytest.mark.parametrize("mode,seed", [
    ("allow", {"over_budget": False}),
    ("hard_block", {}),
    ("allow", {"justification": "Line down, part needed this week"}),
    ("allow", {"status": "submitted"}),
    ("allow", {"status": "approved"}),
])
async def test_not_shown_when_the_form_would_not_ask(
        test_engine, requester_client, set_mode, mode, seed):
    await set_mode(mode)
    pr_id, _ = await _seed(test_engine, _uid(requester_client), **seed)
    body = await _preflight(requester_client, pr_id)
    assert not _found(body)
    assert body["allowed"] is True


@pytest.mark.parametrize("stored,available,shown", [
    # Saved as over budget, the budget was raised since: the form asks nothing.
    (True, "5000.00", False),
    # Saved as within budget, the money has gone since: the form asks.
    (False, "100.00", True),
    (True, "100.00", True),
    (False, "5000.00", False),
    # Exactly the available balance is within budget (OBG-001: exceeds).
    (True, "750.00", False),
])
async def test_the_balance_now_decides_as_on_the_form(
        test_engine, requester_client, set_mode, engine_and_budget, stored, available, shown):
    await set_mode("allow")
    engine_and_budget["available"] = available
    pr_id, _ = await _seed(test_engine, _uid(requester_client), over_budget=stored)
    assert bool(_found(await _preflight(requester_client, pr_id))) is shown


# ── told to the assistant only: submitting is unchanged ───────────────────────


async def test_the_submit_route_does_not_raise_it(
        test_engine, requester_client, set_mode, monkeypatch):
    await set_mode("allow")
    pr_id, _ = await _seed(test_engine, _uid(requester_client))
    sent = []

    async def _delegate(doc_type, doc_id, action, comment, token, **kw):
        sent.append((doc_type, doc_id, action))
    monkeypatch.setattr("app.api.v1.pr.delegate_action", _delegate)

    r = await requester_client.post(f"/api/v1/pr/{pr_id}/action", json={"action": "submit"})
    assert r.status_code == 200, r.text
    assert sent == [("pr", str(pr_id), "submit")]
    async with _factory(test_engine)() as db:
        pr = await db.get(PurchaseRequest, pr_id)
        assert CHECK not in {c.id for c in field_checks_for("pr", pr)}


# ── the chat ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("question", [
    "Why can't I submit this PR?", "为什么这张采购申请不能提交？"])
async def test_the_chat_lists_it_whatever_the_model_says(
        test_engine, requester_client, set_mode, monkeypatch, question):
    await set_mode("allow")
    pr_id, number = await _seed(test_engine, _uid(requester_client))
    handed = []

    async def _plan(schema, message, context=None, retry_error=None, history=None):
        return {"kind": "check", "doc_type": "pr", "action": "submit"}

    async def _narrate(message, doc_number, preflight):
        handed.append(preflight)
        return {"text": "Nothing is blocking it.", "usage": {}}

    async def _same(text, question, language):
        return {"text": text, "usage": {}}
    monkeypatch.setattr(assistant_llm, "plan", _plan)
    monkeypatch.setattr(assistant_llm, "narrate_preflight", _narrate)
    monkeypatch.setattr(assistant_llm, "render_fixed_reply", _same)

    r = await requester_client.post(CHAT, json={
        "message": question,
        "context": {"app": "epms", "route": f"/pr/{pr_id}", "doc_type": "pr",
                    "doc_id": str(pr_id)}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "preflight"
    assert body["sources"]["document"] == number
    assert body["sources"]["allowed"] is False
    # The panel draws the failed checks from here, not from the model's words.
    assert [c["message"] for c in body["preflight"]["checks"] if not c["passed"]] == [MESSAGE]
    # And the model is told, so it has no reason to say otherwise.
    assert [c["id"] for c in handed[0]["checks"] if not c["passed"]] == [CHECK]
    assert handed[0]["allowed"] is False
    # What is said first is the code's, and "nothing is blocking it" is gone.
    assert body["answer"].startswith(
        f"{number} cannot be submitted yet: {MESSAGE}." if question.isascii()
        else f"{number} 现在还不能提交：{MESSAGE}。"), body["answer"]
    assert "Nothing is blocking" not in body["answer"]


@pytest.mark.parametrize("said,kept", [
    ("这张采购申请可以提交，没有任何阻碍。", False), ("It can be submitted. Nothing is in the way.", False),
    ("填写超预算理由后就可以提交。", True), ("Once the justification is filled in, it can be submitted.", True),
    ("供应商和预算科目都已填写。", True), ("The vendor and the budget account are filled in.", True)])
async def test_only_the_sentence_that_contradicts_the_check_is_removed(said, kept):
    from app.api.v1.assistant_chat import _with_gate_conclusion
    result = {"allowed": False, "complete": True, "checks": [{"passed": True, "message": None},
                                                              {"passed": False, "message": MESSAGE}]}
    out = await _with_gate_conclusion(said, "PR-1", result, "为什么不能提交？" if not said.isascii() else "Why can't I submit it?")
    assert (said in out) is kept and MESSAGE in out.split("\n")[0]


async def test_nothing_is_said_for_a_pr_that_can_be_submitted_or_a_partial_list():
    from app.api.v1.assistant_chat import _with_gate_conclusion
    failed = [{"passed": False, "message": MESSAGE}]
    for result in ({"allowed": True, "complete": True, "checks": []}, {"allowed": False, "complete": False, "checks": failed}):
        assert await _with_gate_conclusion("It can be submitted.", "PR-1", result, "Why?") == "It can be submitted."
