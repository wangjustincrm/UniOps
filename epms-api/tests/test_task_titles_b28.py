"""ISS-0272 / ISS-0308: the Task Inbox titles epms-api writes.

The task types only epms-api writes follow one pattern:

    <Label in Title Case> — <document number>[ — <context>]

Before, titles mixed Title Case ("Collect Goods: GR-…") with sentence case
("Awaiting credit note — INV-…", "Match invoice INV-… to PO", "Re-match invoice
INV-…") and separators (":", "for", "to PO", "—"). Types the approval engine also
writes (create_po, place_order, create_prepayment_pa, approve_* / revise_*) keep
the engine's wording so one inbox group never mixes two styles. Rows written
before the change keep their old titles; only new tasks get the new one.

Every title also fits tasks.title (varchar 255): a 255-character GR title used
to make New GR fail with a 500 (ISS-0308).
"""
import ast
import pathlib
import uuid
from types import SimpleNamespace

import pytest

from app.models.task import Task
from app.services.task_titles import MAX_LEN, fit_title, task_title

APP = pathlib.Path(__file__).resolve().parent.parent / "app"

# Wording the approval engine (approval-api crud/engine.py) writes for the same
# task types. epms-api keeps it byte for byte, length cap aside.
ENGINE_WORDING = ("Create PO: ", "Place Order: ", "Create Prepayment PA: ",
                  "Approve PR: ", "Revise PR: ", "Approve PO: ", "Revise PO: ")

# Dead helpers nobody calls (crud/pa.py _create_task / _create_revise_task: the
# legacy PA action() was removed); left as they are.
DEAD_CODE = {("crud/pa.py", "Approve PA: "), ("crud/pa.py", "Revise PA: ")}

# Words a Title Case label may keep in lower case.
SMALL_WORDS = {"to", "for", "of", "on", "and", "a", "an", "the"}


def test_task_title_joins_label_number_and_context():
    assert task_title("Awaiting Credit Note", "INV-2026-0899") == "Awaiting Credit Note — INV-2026-0899"
    assert task_title("Collect Goods", "GR-1", "Pump delivery") == "Collect Goods — GR-1 — Pump delivery"
    # Empty / missing context is dropped, not shown as a dangling separator.
    assert task_title("Create Payment Application", "PO-1", None, "  ") == "Create Payment Application — PO-1"
    # No document number (the NC sync run failure): label and context only.
    assert task_title("Resolve NC Sync Error", None, "NC purchase sync run failed") == \
        "Resolve NC Sync Error — NC purchase sync run failed"


def test_the_cap_is_the_task_title_column():
    assert MAX_LEN == Task.__table__.c.title.type.length == 255


def test_task_title_shortens_only_the_last_part():
    long_title = "Hydraulic pump delivery " * 20          # 480 characters
    t = task_title("Acknowledge Goods Receipt", "GR-20261127-0001", long_title)
    # A space left at the cut is dropped, so the result can be one short.
    assert MAX_LEN - 1 <= len(t) <= MAX_LEN
    assert t.startswith("Acknowledge Goods Receipt — GR-20261127-0001 — Hydraulic pump")
    assert t.endswith("…") and not t.endswith(" …")
    # Several context parts: only the last one is cut.
    t = task_title("Confirm Service Period", "AGR-202611-0003", "2027-01", "x" * 300)
    assert t.startswith("Confirm Service Period — AGR-202611-0003 — 2027-01 — xxx")
    assert len(t) == MAX_LEN and t.endswith("x…")
    # At exactly the limit nothing is cut.
    head = "Collect Goods — GR-1 — "
    exact = "y" * (MAX_LEN - len(head))
    assert task_title("Collect Goods", "GR-1", exact) == head + exact


def test_fit_title_keeps_the_engine_wording_byte_for_byte():
    assert fit_title("Create PO: PR-20261120-0001 — ", "Test-11-20") == \
        "Create PO: PR-20261120-0001 — Test-11-20"
    # Trailing spaces in a document title stay, as the engine writes them.
    assert fit_title("Place Order: PO-909-2608-01 — ", "Payroll Training ") == \
        "Place Order: PO-909-2608-01 — Payroll Training "
    t = fit_title("Create PO: PR-20261120-0001 — ", "z" * 255)
    assert len(t) == MAX_LEN and t.startswith("Create PO: PR-20261120-0001 — zzz") and t.endswith("z…")


def _label_strings(node):
    """The label literal(s) passed as task_title's first argument."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return _label_strings(node.body) + _label_strings(node.orelse)
    return None


def _fstring_start(node) -> str | None:
    """The literal text an f-string starts with."""
    if isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
        return node.values[0].value
    return None


def _is_title_case(label: str) -> bool:
    words = label.split()
    return bool(words) and all(
        w[0].isupper() or (i > 0 and w in SMALL_WORDS) for i, w in enumerate(words))


def _title_sites():
    """(file, line, value node) for every Task(title=…) and every `<x>.title = …`
    on a task object in app/."""
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(APP).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "Task"):
                for kw in node.keywords:
                    if kw.arg == "title":
                        yield rel, kw.value.lineno, kw.value
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if (isinstance(t, ast.Attribute) and t.attr == "title"
                            and isinstance(t.value, ast.Name)
                            and t.value.id in {"task", "exc_task", "existing"}):
                        yield rel, node.lineno, node.value


def _is_call(node, name):
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name


def test_every_task_title_in_epms_api_uses_the_one_pattern_and_fits():
    bad = []
    seen = engine = 0
    for rel, line, value in _title_sites():
        start = _fstring_start(value)
        if start is not None and (rel, start) in DEAD_CODE:
            continue
        seen += 1
        if isinstance(value, ast.Name):
            # A local built just above (invoices.py assign-match: `title = task_title(...)`).
            continue
        if _is_call(value, "fit_title"):
            # Engine wording, kept as the engine writes it; capped only.
            head = _fstring_start(value.args[0]) if value.args else None
            if head is None or not head.startswith(ENGINE_WORDING):
                bad.append(f"{rel}:{line} fit_title() is only for the engine's wording: {head!r}")
            engine += 1
            continue
        if not _is_call(value, "task_title"):
            bad.append(f"{rel}:{line} does not use task_title() (uncapped title)")
            continue
        labels = _label_strings(value.args[0]) if value.args else None
        if not labels or not all(_is_title_case(lbl) for lbl in labels):
            bad.append(f"{rel}:{line} label is not a Title Case literal: {labels}")
    assert seen > 20, "the scan found too few task titles — has the code moved?"
    assert engine == 9, f"expected the 9 engine-wording titles (pr.py 3, po.py 4, task.py 2), found {engine}"
    assert bad == [], "\n".join(bad)

def test_every_local_title_variable_is_built_with_task_title():
    """invoices.py assign-match picks the title per route into a local `title`."""
    src = (APP / "api/v1/invoices.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    titles = [n for n in ast.walk(tree) if isinstance(n, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == "title" for t in n.targets)]
    assert titles, "assign-match no longer builds a local title"
    for n in titles:
        assert isinstance(n.value, ast.Call) and getattr(n.value.func, "id", None) == "task_title", \
            f"invoices.py:{n.lineno}"


def test_nc_sync_error_titles():
    from app.services.nc_purchase_sync import error_tasks

    title, _ = error_tasks._vendor_gap_text(
        {"number": "PO-082-2610-01", "supplier_code": "0001145", "supplier_name": "Beijing Ruiyu Bio"})
    assert title == ("Import ERP Vendor — PO-082-2610-01 — ERP supplier 0001145 "
                     "(Beijing Ruiyu Bio) has no vendor in EPMS")
    title, _ = error_tasks._collision_text("PO-029-2609-01")
    assert title == "Resolve NC Sync Error — PO-029-2609-01 — no free document number"


def test_resolve_exception_and_attach_receipts_titles():
    from app.api.v1.invoices import build_exception_task
    from app.crud.attach_receipts_task import _build_task

    inv = SimpleNamespace(id=uuid.uuid4(), internal_ref="INV-2026-0868",
                          vendor_name="Acme", total_amount=10)
    assert build_exception_task(inv, "Over tolerance.", None).title == \
        "Resolve Match Exception — INV-2026-0868"
    agr = SimpleNamespace(number="AGR-202611-0022", title="Office supplies")
    assert _build_task(inv, agr, None, "ap_clerk").title == \
        "Attach Invoice Receipts — INV-2026-0868 — AGR-202611-0022"


@pytest.mark.asyncio
async def test_physical_gr_tasks_use_the_one_pattern(admin_client, test_engine, monkeypatch):
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.models.task import Task
    from tests.test_gr import GR_URL, _create_gr, _make_issued_po

    async def _noop(to, subject, html, **kwargs):
        return None
    monkeypatch.setattr("app.services.email.send_email", _noop)

    po, _ = await _make_issued_po(admin_client, test_engine, "VND-B28B-GR")
    gr = await _create_gr(admin_client, po["id"])

    async def open_titles():
        factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as db:
            rows = (await db.execute(select(Task).where(
                Task.document_id == uuid.UUID(gr["id"]),
                Task.is_completed.is_(False)))).scalars().all()
        return {t.type: t.title for t in rows}

    assert (await open_titles()).get("acknowledge_gr") == \
        f"Acknowledge Goods Receipt — {gr['number']} — Hydraulic Pump Delivery"

    r = await admin_client.post(f"{GR_URL}/{gr['id']}/action", json={"action": "acknowledge"})
    assert r.status_code == 200, r.text
    assert (await open_titles()).get("collect_goods") == \
        f"Collect Goods — {gr['number']} — Hydraulic Pump Delivery"


@pytest.mark.asyncio
async def test_service_gr_task_keeps_the_prefix_the_inboxes_group_by(admin_client, test_engine, monkeypatch):
    """EPMS taskTypes.ts taskGroupType, Portal epmsGroupType and guide_view
    inbox_group_type group a service GR's acknowledge_gr task by the title
    prefix "Confirm Service Completion" (ISS-0179); the new title keeps it."""
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.models.task import Task
    from app.services import guide_view
    from tests.test_gr import _create_gr, _make_issued_po

    async def _noop(to, subject, html, **kwargs):
        return None
    monkeypatch.setattr("app.services.email.send_email", _noop)

    po, _ = await _make_issued_po(admin_client, test_engine, "VND-B28B-SVC", po_type=4)
    gr = await _create_gr(admin_client, po["id"])
    assert gr["gr_type"] == "service"
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        task = (await db.execute(select(Task).where(
            Task.document_id == uuid.UUID(gr["id"]), Task.type == "acknowledge_gr",
            Task.is_completed.is_(False)))).scalar_one()
    assert task.title == f"Confirm Service Completion — {gr['number']} — Hydraulic Pump Delivery"
    assert guide_view.inbox_group_type({"type": task.type, "title": task.title}) == "confirm_service_gr"

class _FakeDb:
    def __init__(self):
        self.added = []

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        return None


@pytest.mark.asyncio
async def test_settlement_and_deposit_refund_titles():
    from decimal import Decimal

    from app.crud import pa as pa_crud

    pa = SimpleNamespace(id=uuid.uuid4(), pa_number="PA-20261116-0002", title="C1 settlement",
                         payment_amount=Decimal("0"), vendor_name="Acme", currency="CAD",
                         deposit_refund_amount=Decimal("100"), agreement_number="AGR-202611-0016",
                         deposit_retained_reason=None)
    db = _FakeDb()
    await pa_crud.create_settlement_confirm_task(db, pa, Decimal("5"))
    assert db.added[0].title == "Confirm Settlement — PA-20261116-0002 — C1 settlement"

    deposit = SimpleNamespace(pa_number="PA-20261101-0001", payment_amount=Decimal("100"))
    pa.title = "Deposit refund — AGR-202611-0016 Deposit agreement"
    db = _FakeDb()
    await pa_crud.create_deposit_refund_confirm_task(db, pa, deposit)
    assert db.added[0].title == \
        "Confirm Deposit Refund — PA-20261116-0002 — Deposit refund — AGR-202611-0016 Deposit agreement"
