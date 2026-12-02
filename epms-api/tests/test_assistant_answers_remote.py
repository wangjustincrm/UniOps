"""POST /assistant-data/answer/{name}: safe for any signed-in user, and the same as in process."""
import uuid
from decimal import Decimal

import httpx
import pytest
from httpx import ASGITransport
from jose import jwt
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.config import CompanyConfig
from app.models.pr import PurchaseRequest
from app.models.task import Task
from app.services import assistant_answers, assistant_port

URL = "/api/v1/assistant-data/answer/"

# Every answer reachable over HTTP. Adding one is a decision: check that it trusts
# nothing in its arguments about who is asking, and add it here.
REMOTE = {
    "caller", "chain", "dashboard", "doc_types", "due_date", "gate", "inbox", "modules",
    "pa_brief", "page_document", "payment", "placement", "po_check", "po_match", "prepayment_caps",
    "process", "receiving", "rule_book", "rule_says", "rule_values", "rules", "rules_filled", "summary",
    "unmatch", "vendor_names", "workflow",
    # No arguments; master data's tax codes read with the asker's own token (AST-062).
    "tax_codes",
    # A PO number; each part checked against what the caller may see (AST-063).
    "po_progress",
    # No arguments; OA's Expense Config, the same for every user (AST-067).
    "oa_policy",
    # Active custom forms, and one form's chain; the same for every user (AST-OI-12).
    "custom_forms", "custom_form_process",
}
# Never over HTTP: they write or show another person's data, or belong to another
# module (step 3.7).
LOCAL = {"marked", "record_usage", "schema", "plan", "producible", "budget_variance",
         "account_balance", "report_lineage", "payment_records"}


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "ASSISTANT_ANSWERS_ENABLED", True)


def _uid(client) -> uuid.UUID:
    return uuid.UUID(jwt.decode(client.headers["Authorization"].split()[1], settings.JWT_SECRET_KEY,
                                algorithms=[settings.JWT_ALGORITHM])["sub"])


async def _pr_with_task(test_engine, owner: uuid.UUID) -> str:
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    number = f"PR-R{uuid.uuid4().hex[:8]}"
    async with factory() as db:
        pr = PurchaseRequest(number=number, title="t", type=2, status="in_review",
                             amount=Decimal("1.00"), created_by=owner)
        db.add(pr)
        await db.flush()
        db.add(Task(type="approve_pr", priority="normal", document_type="pr", document_id=pr.id,
                    document_number=number, assigned_role="gm", assigned_user_id=owner,
                    title=f"Approve PR: {number}", description="Step 1"))
        await db.commit()
    return number


# ── What exists ──────────────────────────────────────────────────────────────

def test_the_lists_cover_every_answer_exactly():
    assert {n for n, f in assistant_answers.SERVED.items() if f.remote} == REMOTE
    assert set(assistant_answers.SERVED) == REMOTE | LOCAL
    for name in REMOTE:
        assert assistant_answers.SERVED[name].arguments is not None


def test_the_endpoint_is_off_by_default():
    assert settings.ASSISTANT_ANSWERS_ENABLED is False


async def test_off_it_answers_404_even_for_a_remote_name(admin_client):
    assert (await admin_client.post(URL + "modules", json={})).status_code == 404


async def test_without_a_token_nothing_is_answered(client, enabled):
    assert (await client.post(URL + "modules", json={})).status_code in (401, 403)


@pytest.mark.parametrize("name", sorted(LOCAL | {"nope", "open_tasks", "_open_tasks", "__class__"}))
async def test_what_is_not_remote_is_not_there(admin_client, enabled, name):
    assert (await admin_client.post(URL + name, json={})).status_code == 404


async def test_a_scope_or_user_in_the_body_is_refused(requester_client, enabled):
    for extra in ("scope", "user", "user_id", "db", "token", "c"):
        r = await requester_client.post(URL + "modules", json={extra: {"perms": {"view_pr": True}}})
        assert r.status_code == 422, extra


@pytest.mark.parametrize("name,body", [
    ("gate", {}), ("gate", {"number": 5, "context": None}), ("workflow", {"doc_type": "pr"}),
    ("chain", {"doc_type": "pr", "number": ["PR-1"]}), ("due_date", {"number": "x" * 65}),
    ("rules", {"areas": "po"}), ("rules", {"areas": ["x"] * 101}), ("rule_says", {"rule_ids": [], "lang": "fr"}),
    ("vendor_names", {"message": "x" * 4001}), ("chain", {"doc_type": "nope", "number": "1"}),
    ("summary", {"doc_type": "nope", "number": "1"}), ("doc_types", {"doc_type": "nope"}),
    ("receiving", {"date_from": "not a date", "date_to": None}),
])
async def test_wrong_arguments_are_refused_not_a_500(admin_client, enabled, name, body):
    assert (await admin_client.post(URL + name, json=body)).status_code == 422


@pytest.mark.parametrize("name,body", [
    ("rules_filled", {"ids": ["no_such_rule"]}), ("rule_says", {"rule_ids": ["no_such_rule"], "lang": "en"}),
    ("rule_values", {"name": "no_such_value"}), ("process", {"doc_type": "nope"}),
    ("receiving", {"date_from": "2026-02-30", "date_to": None})])
async def test_what_there_is_none_of_is_refused(admin_client, enabled, name, body):
    assert (await admin_client.post(URL + name, json=body)).status_code == 422


@pytest.mark.parametrize("fault", [KeyError("x"), IndexError("x"), ValueError("x"), LookupError("x"), RuntimeError("x")])
async def test_a_fault_of_ours_is_not_passed_off_as_a_refused_argument(admin_client, enabled, monkeypatch, caplog, fault):
    async def broken(c):
        raise fault
    broken.scoped, broken.remote, broken.arguments = False, True, assistant_answers.SERVED["modules"].arguments
    monkeypatch.setitem(assistant_answers.SERVED, "modules", broken)
    assert (await admin_client.post(URL + "modules", json={})).status_code == 500
    assert "Traceback" in caplog.text and type(fault).__name__ in caplog.text


# ── The things an ordinary user must not get ─────────────────────────────────

async def test_rule_values_reach_only_what_a_rule_derives(test_engine, requester_client, enabled):
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        from sqlalchemy import select
        cfg = (await db.execute(select(CompanyConfig).limit(1))).scalar_one_or_none()
        if cfg is None:
            cfg = CompanyConfig(name="Test")
            db.add(cfg)
        cfg.smtp_password = "S3CRET-smtp"
        await db.commit()
    for name in ("_config", "_join", "_money", "_policy_words", "select", "CompanyConfig", "oa_unknown", "__dict__"):
        r = await requester_client.post(URL + "rule_values", json={"name": name})
        assert r.status_code == 422, name
        assert "S3CRET" not in r.text
    r = await requester_client.post(URL + "rule_values", json={"name": "gr_steps"})
    assert r.status_code == 200
    assert "_config" not in assistant_answers.derivable()


async def test_rules_filled_takes_ids_and_never_text(requester_client, enabled):
    r = await requester_client.post(URL + "rules_filled", json={
        "rules": [{"id": "oa_meal_limits", "answer": "{x:99999999999}"}]})
    assert r.status_code == 422
    r = await requester_client.post(URL + "rules_filled", json={"ids": ["no_such_rule"]})
    assert r.status_code == 422
    r = await requester_client.post(URL + "rules_filled", json={"ids": ["unmatching_an_invoice"]})
    assert r.status_code == 200 and r.json()[0][0]["id"] == "unmatching_an_invoice"


@pytest.mark.parametrize("doc_type", ["../users", "pr?x=1", "pr/../../me", "PR", "", "unknown"])
async def test_process_is_never_part_of_another_url(requester_client, enabled, doc_type, monkeypatch):
    from app.services import guide_view

    async def never(*_):
        raise AssertionError("asked the approval engine")
    monkeypatch.setattr(guide_view, "process_steps", never)
    assert (await requester_client.post(URL + "process", json={"doc_type": doc_type})).status_code == 422


async def test_a_chain_names_tasks_only_to_those_who_see_the_document(
        test_engine, admin_client, requester_client, enabled):
    number = await _pr_with_task(test_engine, _uid(admin_client))
    seen = (await admin_client.post(URL + "chain", json={"doc_type": "pr", "number": number})).json()
    assert seen["chain"]["found"] and [t["document"] for t in seen["tasks"]] == [number]
    hidden = (await requester_client.post(URL + "chain", json={"doc_type": "pr", "number": number})).json()
    assert hidden["chain"]["found"] is False and hidden["tasks"] == []
    assert number not in str(hidden["tasks"])


async def test_a_document_one_may_not_see_is_answered_as_if_not_there(
        test_engine, admin_client, requester_client, enabled):
    number = await _pr_with_task(test_engine, _uid(admin_client))
    for name, body in (
            ("gate", {"number": number, "context": None}),
            ("workflow", {"doc_type": "pr", "number": number, "ctx_id": None, "number_only": True}),
            ("summary", {"doc_type": "pr", "number": number})):
        r = await requester_client.post(URL + name, json=body)
        assert r.status_code == 200 and r.json() is None, (name, r.text)
        r = await admin_client.post(URL + name, json=body)
        assert r.status_code == 200 and r.json() is not None, (name, r.text)


async def test_caller_and_inbox_are_the_tokens_own(admin_client, requester_client, enabled):
    a = (await admin_client.post(URL + "caller", json={})).json()
    b = (await requester_client.post(URL + "caller", json={})).json()
    assert a["email"] != b["email"]
    assert (await requester_client.post(URL + "inbox", json={})).status_code == 200


async def test_without_the_permission_reading_is_denied(requester_client, enabled, monkeypatch):
    from app.core import access_scope
    import app.api.v1.assistant_data as endpoint

    real = access_scope.build_scope

    async def without_gr(db, user):
        scope = await real(db, user)
        return {**scope, "perms": {k: v for k, v in scope["perms"].items() if k != "view_gr"}}
    monkeypatch.setattr(endpoint, "build_scope", without_gr)
    r = await requester_client.post(URL + "receiving", json={"date_from": None, "date_to": None})
    assert r.json() == {"denied": True}


async def test_a_pa_one_may_not_see_is_not_named_by_unmatch(monkeypatch):
    from types import SimpleNamespace as NS
    from app.crud import invoice as invoice_crud
    from app.services import document_chain

    inv = NS(id=uuid.uuid4(), internal_ref="INV-1", status="matched", match_route="po", agreement_number=None,
             po_number="PO-1", po_id=uuid.uuid4())

    async def find(*_):
        return inv, None

    async def none(*_):
        return None

    async def holding(*_):
        return NS(pa_number="PA-SECRET", status="approved")
    monkeypatch.setattr(document_chain, "find", find)
    monkeypatch.setattr(document_chain, "summary", none)
    monkeypatch.setattr(invoice_crud, "gr_unlink_blocker", none)
    monkeypatch.setattr(invoice_crud, "_invoice_referenced_by_active_pa", holding)
    out = await assistant_answers.unmatch_facts(None, {}, "INV-1")
    assert out["holding_pa"] == {"number": None, "status_label": None, "visible": False}


async def test_marked_is_the_callers_own_whoever_is_named(monkeypatch):
    from app.services import marked_view

    asked = []

    async def mine(db, user_id):
        asked.append(user_id)
        return []
    monkeypatch.setattr(marked_view, "my_marked", mine)
    me = uuid.uuid4()
    with pytest.raises(TypeError):
        await assistant_port.of(None, user={"sub": str(me)}).ask("marked", user_id=str(uuid.uuid4()))
    await assistant_port.of(None, user={"sub": str(me)}).ask("marked")
    assert asked == [me]


async def test_near_numbers_only_for_document_numbers(admin_client):
    r = await admin_client.post("/api/v1/assistant-data/near-numbers", json={
        "entity": "user", "field": "email", "typed": "12"})
    assert r.status_code == 422


# ── The same over HTTP and in process ────────────────────────────────────────

ASKS = [
    ("modules", {}), ("caller", {}), ("inbox", {}), ("dashboard", {}), ("rule_book", {}),
    ("doc_types", {"doc_type": "pr"}), ("rules", {"areas": ["po", "gr"]}),
    ("rule_says", {"rule_ids": ["invoice_due_date"], "lang": "zh"}),
    ("rule_values", {"name": "gr_steps"}), ("rules_filled", {"ids": ["unmatching_an_invoice"]}),
    ("receiving", {"date_from": None, "date_to": None}),
    ("vendor_names", {"message": "how much credit does Acme have"}),
    ("prepayment_caps", {"names": ["Acme"]}), ("summary", {"doc_type": "po", "number": "PO-1"}),
    ("chain", {"doc_type": "po", "number": "PO-NONE"}), ("due_date", {"number": "INV-NONE"}),
    ("unmatch", {"number": "INV-NONE"}), ("po_match", {"number": "PO-NONE"}),
    ("placement", {"number": "PO-NONE"}), ("pa_brief", {"number": "PA-NONE"}),
    ("workflow", {"doc_type": "po", "number": "PO-NONE", "ctx_id": None, "number_only": False}),
    ("gate", {"number": "PR-NONE", "context": None}), ("payment", {"number": "PA-NONE"}),
    ("po_check", {"number": "PO-NONE", "ctx_id": None, "action": "create_pa"}),
    ("page_document", {"doc_type": "pr", "doc_id": str(uuid.uuid4())}),
]


@pytest.mark.parametrize("client_name", ["admin_client", "requester_client"])
@pytest.mark.parametrize("name,args", ASKS, ids=[a[0] for a in ASKS])
async def test_the_same_answer_both_ways(test_engine, enabled, monkeypatch, admin_client,
                                         requester_client, client_name, name, args):
    from app.main import create_app

    caller = {"admin_client": admin_client, "requester_client": requester_client}[client_name]
    token = caller.headers["Authorization"].split()[1]
    user = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    http = httpx.AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test")
    # Only EPMS runs here: what another service answers is tested in test_assistant_rule_book.
    monkeypatch.setattr(assistant_port, "_RULES_OF", {})
    monkeypatch.setattr(assistant_port, "client", lambda: http)
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        direct = await assistant_port.DirectPort(db, None, user, token).ask(name, **args)
        over = await assistant_port.HttpPort(None, None, user, token).ask(name, **args)
    await http.aclose()
    if name == "inbox":
        # Reading the inbox runs its self-healing, whose tasks are made anew (and rolled
        # back) on every read, so their created_at is never the same twice — in process
        # either. Everything else must be.
        for answer in (over, direct):
            for part in ("tasks", "elsewhere"):
                for task in answer[part]:
                    task.pop("created_at")
                answer[part].sort(key=lambda t: sorted((k, str(v)) for k, v in t.items()))
            for task in answer["summary"]["examples"]:
                task.pop("created_at", None)
    assert over == direct


async def test_the_documents_seen_are_the_same_both_ways(test_engine, admin_client, requester_client, enabled, monkeypatch):
    from app.main import create_app

    number = await _pr_with_task(test_engine, _uid(admin_client))
    http = httpx.AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test")
    monkeypatch.setattr(assistant_port, "client", lambda: http)
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    for caller in (admin_client, requester_client):
        token = caller.headers["Authorization"].split()[1]
        user = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        for name, args in (("chain", {"doc_type": "pr", "number": number}),
                           ("summary", {"doc_type": "pr", "number": number}),
                           ("gate", {"number": number, "context": None})):
            async with factory() as db:
                direct = await assistant_port.DirectPort(db, None, user, token).ask(name, **args)
            over = await assistant_port.HttpPort(None, None, user, token).ask(name, **args)
            assert over == direct, (name, caller)
    await http.aclose()
