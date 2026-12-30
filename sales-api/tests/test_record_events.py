"""Automatic record events (design A1, app/platform/record_events.py): a record written through a unit of work raises
RecordCreated / RecordUpdated / RecordDeleted — exactly one per write, the changed columns' names on an update (the
same ones the audit row records), nothing for a write that changes nothing, a failed flush or an undone savepoint —
and they are dispatched before COMMIT, a handler's own writes in a further round. What never raises is named here."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

import app.models  # noqa: F401 — every class line has run
from app.db.session import SESSION_OPTIONS
from app.models.config import Item, Partner
from app.models.lots import LotRow
from app.models.records import AuditRecord, NotificationRecord
from app.platform.actors import SYSTEM_ACTOR
from app.platform.audit import AuditTrail
from app.platform.events import HandlerRegistry, RecordCreated, RecordDeleted, RecordEvent, RecordUpdated
from app.platform.record_events import raises_events
from app.platform.records import record_types_of
from app.platform.uow import Savepoint, UnitOfWorkFactory


@pytest_asyncio.fixture
async def uows(db_engine):
    async with db_engine.begin() as conn:
        await conn.execute(sa.text("TRUNCATE sales_partners, sales_notifications, sales_audit RESTART IDENTITY CASCADE"))
    seen: list[RecordEvent] = []
    handlers = HandlerRegistry()

    async def note(event, uow):  # noqa: ARG001
        seen.append(event)

    handlers.on(RecordEvent, note)
    factory = UnitOfWorkFactory(async_sessionmaker(db_engine, **SESSION_OPTIONS), handlers=handlers,
                                audit=AuditTrail(AuditRecord))
    factory.seen = seen
    return factory


def _partner(code="EVT", name="Events Inc"):
    return Partner(code=code, name=name, abbrev=code, channel="MANUAL", settlement_mode="PREPAID", sending_mode="AUTOMATIC",
                   delay_minutes=0, invoice_method="NONE", dc_routing_required=False, version=1)


def _shape(events):
    return [(type(e).__name__, e.record_type, e.record_id, getattr(e, "fields", None)) for e in events]


async def _create(uows, code="EVT"):
    async with uows(SYSTEM_ACTOR) as u:
        u.session.add(_partner(code))
        await u.commit()
    uows.seen.clear()


async def test_a_create_raises_one_record_created_dispatched_before_commit(uows):
    async with uows(SYSTEM_ACTOR) as u:
        u.session.add(_partner())
        await u.commit()
    assert _shape(uows.seen) == [("RecordCreated", "sales.partner", "EVT", None)]
    assert uows.seen[0].actor is SYSTEM_ACTOR and uows.seen[0].entity == "sales_partners" == Partner.__table__.name


async def test_an_update_names_the_changed_columns_as_the_audit_does(uows, db_engine):
    await _create(uows)
    async with uows(SYSTEM_ACTOR) as u:
        p = (await u.session.execute(sa.select(Partner).where(Partner.code == "EVT"))).scalar_one()
        p.name, p.delay_minutes = "Renamed", 5
        await u.commit()
    assert _shape(uows.seen) == [("RecordUpdated", "sales.partner", "EVT", ("delay_minutes", "name"))]
    async with db_engine.connect() as c:
        after = (await c.execute(sa.text("SELECT after FROM sales_audit WHERE action = 'update' ORDER BY id DESC LIMIT 1"))).scalar_one()
    assert tuple(sorted(after)) == uows.seen[0].fields  # names only: the values stay in the audit


async def test_a_write_that_changes_nothing_raises_nothing(uows):
    await _create(uows)
    async with uows(SYSTEM_ACTOR) as u:
        p = (await u.session.execute(sa.select(Partner).where(Partner.code == "EVT"))).scalar_one()
        p.name = "Events Inc"  # the same value
        await u.commit()
    assert uows.seen == []


async def test_a_delete_raises_one_record_deleted_with_its_key(uows):
    await _create(uows)
    async with uows(SYSTEM_ACTOR) as u:
        p = (await u.session.execute(sa.select(Partner).where(Partner.code == "EVT"))).scalar_one()
        await u.session.delete(p)
        await u.commit()
    assert _shape(uows.seen) == [("RecordDeleted", "sales.partner", "EVT", None)]


async def test_an_undone_savepoint_drops_its_events_a_kept_one_keeps_them(uows):
    async with uows(SYSTEM_ACTOR) as u:
        sp = await Savepoint.begin(u)
        u.session.add(_partner("UNDONE"))
        await u.session.flush()
        assert len(u.events) == 1  # raised at its flush
        await sp.undo()
        async with Savepoint.of(u):
            u.session.add(_partner("KEPT"))
        await u.commit()
    assert _shape(uows.seen) == [("RecordCreated", "sales.partner", "KEPT", None)]


async def test_a_failed_flush_raises_nothing(uows):
    await _create(uows, "DUP")
    async with uows(SYSTEM_ACTOR) as u:
        u.session.add(_partner("DUP"))
        with pytest.raises(IntegrityError):
            await u.session.flush()
        assert len(u.events) == 0
    assert uows.seen == []


async def test_a_flush_that_failed_in_a_savepoint_leaves_nothing_for_the_next_one(uows):
    await _create(uows, "DUP")
    async with uows(SYSTEM_ACTOR) as u:
        sp = await Savepoint.begin(u)
        u.session.add(_partner("DUP"))
        with pytest.raises(IntegrityError):
            await u.session.flush()
        await sp.undo()
        u.session.add(_partner("NEXT"))
        await u.commit()
    assert _shape(uows.seen) == [("RecordCreated", "sales.partner", "NEXT", None)]


async def test_a_savepoint_whose_keep_fails_raises_nothing(uows):
    await _create(uows, "DUP")
    async with uows(SYSTEM_ACTOR) as u:
        with pytest.raises(IntegrityError):
            async with Savepoint.of(u):
                u.session.add(_partner("DUP"))  # flushed by keep(), refused there: undone with its events
        assert len(u.events) == 0
        u.session.add(_partner("AFTER"))
        await u.commit()
    assert _shape(uows.seen) == [("RecordCreated", "sales.partner", "AFTER", None)]


async def test_a_handler_s_own_writes_are_dispatched_in_a_further_round(uows):
    async def rename_once(event, uow):
        if isinstance(event, RecordCreated) and event.record_id == "EVT":
            p = (await uow.session.execute(sa.select(Partner).where(Partner.code == "EVT"))).scalar_one()
            p.name = "Named by a handler"

    uows.handlers.on(RecordCreated, rename_once)
    async with uows(SYSTEM_ACTOR) as u:
        u.session.add(_partner())
        await u.commit()
    assert _shape(uows.seen) == [("RecordCreated", "sales.partner", "EVT", None),
                                 ("RecordUpdated", "sales.partner", "EVT", ("name",))]


async def test_a_record_flushed_without_an_actor_is_refused_and_raises_nothing(uows):
    async with uows(SYSTEM_ACTOR) as u:
        u.session.add(NotificationRecord(event_type="evt.noact", channel="TASK", recipients=[], subject="Not a record"))
        u.session.info["actor"] = None
        u.session.add(_partner("NOACT"))
        with pytest.raises(RuntimeError, match="flushed without an actor"):
            await u.session.flush()
        assert len(u.events) == 0
    assert uows.seen == []


async def test_a_model_that_is_not_a_record_type_raises_nothing(uows):
    async with uows(SYSTEM_ACTOR) as u:
        u.session.add(NotificationRecord(event_type="evt.test", channel="TASK", recipients=[], subject="Events"))
        await u.commit()
    assert uows.seen == []


def test_every_record_type_on_a_table_raises_events_and_a_read_model_none():
    on_tables = {t.key for t in record_types_of() if raises_events(t.model)}
    assert on_tables == {t.key for t in record_types_of()} - {"sales.lot"}
    assert raises_events(Partner) and raises_events(Item)
    assert not raises_events(LotRow)  # the lot: a read model (a select), never flushed
    assert not raises_events(NotificationRecord)  # not a record type (tests/test_record_types.py NOT_RECORDS)


# Writes that bypass the flush (Core / ORM-bulk insert, update, delete) raise no record event. Each one is named here
# with why; a new one fails until it is (raise the events yourself, or say why not).
# On a record type's model, named in the statement:
BYPASS_ALLOWED = {
    ("app/scripts/import_zoho_history.py", "update", "Shipment"): "history replay script: marks replayed rows, notifies nothing",
    ("app/scripts/redact_card_documents.py", "update", "Document"): "card-data redaction script (Core on the table)",
    ("app/services/config/customer_tree.py", "update", "Order"): "an order's filing under the customer and geography trees: "
                                                          "derived bookkeeping, no event (a person's re-filing is an "
                                                          "ORM write and raises one)",
    # F0.1c made these models records; their bulk writes stay as they are (Design 2026-11-30: not changed in F0.1c).
    ("app/services/intake/gateway_base.py", "update", "Connection"): "a gateway's read cursor: scheduler bookkeeping, no new "
                                                              "version or audit row (an open edit form stays valid)",
    ("app/services/intake/shopify_intake.py", "update", "Connection"): "Shopify's read cursor: scheduler bookkeeping, as above",
    ("app/services/intake/amazon_intake.py", "update", "Connection"): "Amazon's orders read cursor: scheduler bookkeeping, as above",
    ("app/services/inventory/stock_counts.py", "delete", "StockMove"): "undoing a Radiant count: each move is audited one by one "
                                                             "(audit_also) before the bulk delete; no event per move",
}
# On a model or table held in a variable (which one, the scan cannot tell): what it is.
DYNAMIC_ALLOWED = {
    ("app/scripts/start_orders_from.py", "delete", "model"): "reset script: bulk-deletes orders and their rows by design "
                                                              "(shipment rows, payments, refunds and their lines, delivery "
                                                              "confirmations among them; no events)",
    ("app/services/intake/cycle.py", "update", "t"): "Connection's table: the scheduler's last-run bookkeeping, no audit "
                                              "row or new version by design",
    ("app/services/intake/gateway_intake.py", "update", "G"): "GatewayTransaction's table: marks a row whose details "
                                                       "failed (raw.details_failed); imported data, no event",
    ("app/platform/audit.py", "insert", "self.model"): "the audit trail's own rows (not a record type)",
    ("app/platform/jobs.py", "update", "m"): "the job runs' table (not a record type)",
    ("app/integrations/epms_tasks.py", "update", "t"): "the shared EPMS tasks table (not Sales')",
    ("app/integrations/epms_tasks.py", "insert", "t"): "the shared EPMS tasks table (not Sales')",
    ("app/integrations/epms_tasks.py", "update", "self.t"): "the shared EPMS tasks table (not Sales')",
    ("app/platform/views.py", "update", "m"): "saved views (UserView, not a record type)",
    ("app/platform/tree.py", "update", "model"): "a moved subtree's path and depth (derived bookkeeping, like a root's "
                                                 "version); the moved node's parent_id goes through the flush and "
                                                 "raises its event",
    ("app/platform/tree.py", "update", "t"): "rebuild_paths: path and depth written again from parent_id (bookkeeping)",
}
APP = Path(__file__).resolve().parents[1] / "app"


SQL_MODULES = ("postgresql", "sqlite", "mysql", "dialects", "sql", "expression", "dml")


def bulk_writes(root: Path) -> tuple[set[tuple[str, str, str]], set[tuple[str, str, str]]]:
    """SQLAlchemy insert / update / delete statements in `root`: (file, verb, model) for those on a record type's model
    (`update(X)`, `update(X.__table__)`, `X.__table__.update()`), and (file, verb, expression) for those on anything
    the scan cannot tell is not a record (a variable, an alias, `rt.model`, a call). A known mapped class that is not a
    record type is left out. Only SQLAlchemy's statements count: a session's `delete(obj)` is a flush."""
    from app.db.base import Base

    records = {t.model.__name__ for t in record_types_of()}
    others = {m.class_.__name__ for m in Base.registry.mappers} - records
    named, dynamic = set(), set()
    for p in sorted(root.rglob("*.py")):
        rel = str(p.relative_to(root.parent))
        tree = ast.parse(p.read_text(encoding="utf-8"))
        verbs, modules = {}, set()
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and (n.module or "").startswith("sqlalchemy"):
                for a in n.names:
                    if a.name in ("insert", "update", "delete"):
                        verbs[a.asname or a.name] = a.name
                    elif a.name in SQL_MODULES:
                        modules.add(a.asname or a.name)
            elif isinstance(n, ast.Import):
                modules |= {a.asname or a.name for a in n.names if a.name.startswith("sqlalchemy")}

        def classify(fn: str, arg: ast.expr) -> None:
            if isinstance(arg, ast.Attribute) and arg.attr == "__table__":
                arg = arg.value
            if isinstance(arg, ast.Name) and arg.id in records:
                named.add((rel, fn, arg.id))
            elif not (isinstance(arg, ast.Name) and arg.id in others):
                dynamic.add((rel, fn, ast.unparse(arg)))

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            if isinstance(f, ast.Name) and f.id in verbs and node.args:
                classify(verbs[f.id], node.args[0])
            elif isinstance(f, ast.Attribute) and f.attr in ("insert", "update", "delete"):
                base = ast.unparse(f.value)
                if base in modules and node.args:  # sa.update(X), pg.insert(X)
                    classify(f.attr, node.args[0])
                elif isinstance(f.value, ast.Attribute) and f.value.attr == "__table__" and not node.args:
                    classify(f.attr, f.value)  # X.__table__.update()
    return named, dynamic


def test_every_write_that_bypasses_the_record_events_is_named():
    named, dynamic = bulk_writes(APP)
    assert named - set(BYPASS_ALLOWED) == set() and dynamic - set(DYNAMIC_ALLOWED) == set()
    assert set(BYPASS_ALLOWED) - named == set() and set(DYNAMIC_ALLOWED) - dynamic == set()  # the lists stay true


def test_the_bypass_scan_bites(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "x.py").write_text(
        "import sqlalchemy as sa\nimport sqlalchemy.dialects.postgresql as pg\nfrom sqlalchemy import update\n"
        "update(Order).values(notes='x')\nupdate(NotificationRecord)\nupdate(model)\nupdate(self.t)\nsession.delete(Order)\n"
        "{}.update(Order)\nsa.delete(Invoice)\nG = Order.__table__\nupdate(G)\nupdate(rt.model)\npg.insert(Item)\n"
        "Partner.__table__.update()\nupdate(type(o))\n")
    named, dynamic = bulk_writes(tmp_path / "app")
    assert named == {("app/x.py", "update", "Order"), ("app/x.py", "delete", "Invoice"), ("app/x.py", "insert", "Item"),
                     ("app/x.py", "update", "Partner")}
    assert dynamic == {("app/x.py", "update", e) for e in ("model", "self.t", "G", "rt.model", "type(o)")}


def test_record_events_name_no_values():
    """Names only (no PII in events): the fields of each event type."""
    from dataclasses import fields
    common = {"actor", "at", "record_type", "record_id", "entity"}
    assert {f.name for f in fields(RecordCreated)} == common == {f.name for f in fields(RecordDeleted)}
    assert {f.name for f in fields(RecordUpdated)} == common | {"fields"}


async def test_a_constraint_error_at_commit_s_first_flush_rolls_back_before_any_handler(uows, db_engine):
    """commit() flushes before it dispatches (A1): a refused write surfaces there — no handler runs, nothing stays."""
    await _create(uows, "DUP")
    called = []
    async with db_engine.connect() as c:
        outbox_before = (await c.execute(sa.text("SELECT count(*) FROM sales_outbox"))).scalar_one()

    async def side_effect(event, uow):  # noqa: ARG001
        called.append(event)

    uows.handlers.on(RecordEvent, side_effect)
    async with uows(SYSTEM_ACTOR) as u:
        u.session.add(_partner("OTHER"))
        u.session.add(_partner("DUP"))
        with pytest.raises(IntegrityError):
            await u.commit()
    assert called == [] and uows.seen == []
    async with db_engine.connect() as c:
        codes = (await c.execute(sa.text("SELECT code FROM sales_partners ORDER BY code"))).scalars().all()
        outbox = (await c.execute(sa.text("SELECT count(*) FROM sales_outbox"))).scalar_one()
    assert codes == ["DUP"] and outbox == outbox_before  # nothing new: not the partner, not an outbox row


async def test_a_handler_that_keeps_writing_is_stopped(uows, db_engine):
    async def rename_again(event, uow):
        if isinstance(event, RecordUpdated):
            p = (await uow.session.execute(sa.select(Partner).where(Partner.code == "EVT"))).scalar_one()
            p.name = f"{p.name}+"

    await _create(uows)
    uows.handlers.on(RecordUpdated, rename_again)
    async with uows(SYSTEM_ACTOR) as u:
        p = (await u.session.execute(sa.select(Partner).where(Partner.code == "EVT"))).scalar_one()
        p.name = "start"
        with pytest.raises(RuntimeError, match="events still raised after 10 dispatches"):
            await u.commit()
    async with db_engine.connect() as c:
        assert (await c.execute(sa.text("SELECT name FROM sales_partners WHERE code = 'EVT'"))).scalar_one() == "Events Inc"
