"""Columns that name a record of any type, and what their stored values mean (design F0.4, app/core/record_refs.py):
every such column is declared, every word the code writes or asks maps to a record type, a table belongs to one record
type only, and every model module is imported (else a new model would escape every guard)."""
from __future__ import annotations

import ast
import pkgutil
from pathlib import Path

import pytest
from sqlalchemy import Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

import app.models
from app.core.record_refs import AUDIT, DOCUMENT_LINKS, OUTBOX
from app.db.base import Base as SalesBase
from app.platform.record_refs import ALIAS, RECORD_REFS, TABLE, StoredRef, alias_of, record_type_for, tables_of
from app.platform.records import record_types_of
from app.services.system.record_files import RECORDS
from tests.test_record_types import NOT_RECORDS

APP = Path(app.models.__file__).resolve().parents[1]
REF_COLUMNS = ("entity_type", "entity", "record_type")


def undeclared(base, refs) -> list[str]:
    """Each column called entity_type / entity / record_type on `base`'s tables that `refs` does not declare."""
    declared = {(r.table, r.column) for r in refs}
    return sorted(f"{t.name}.{c.name}" for t in base.metadata.sorted_tables for c in t.columns
                  if c.name in REF_COLUMNS and (t.name, c.name) not in declared)


def test_every_column_that_names_a_record_is_declared():
    assert {(RECORD_REFS.get(k).table, RECORD_REFS.get(k).column) for k in RECORD_REFS.keys()} == {
        ("sales_document_links", "entity_type"), ("sales_audit", "entity"), ("sales_outbox", "entity_type")}
    assert undeclared(SalesBase, [RECORD_REFS.get(k) for k in RECORD_REFS.keys()]) == []


def test_an_undeclared_one_is_caught():
    class Base(DeclarativeBase):
        pass

    class Pins(Base):
        __tablename__ = "pt_pins"
        id: Mapped[int] = mapped_column(primary_key=True)
        record_type: Mapped[str] = mapped_column(String(40))
        record_id: Mapped[int] = mapped_column(Integer)

    assert undeclared(Base, []) == ["pt_pins.record_type"]
    assert undeclared(Base, [StoredRef("pt_pins", "record_type", TABLE)]) == []


# ALIAS: the file links' words.

def test_each_link_word_names_a_record_type_and_back():
    types = record_types_of()
    assert {w: record_type_for(DOCUMENT_LINKS, w, types).key for w in DOCUMENT_LINKS.aliases} == {
        "order": "sales.order", "transfer": "sales.transfer"}
    assert alias_of(DOCUMENT_LINKS, "sales.order") == "order"
    assert set(RECORDS) == set(DOCUMENT_LINKS.aliases)  # the attachments' kinds are exactly the link words


def test_a_word_that_names_nothing_is_refused():
    with pytest.raises(KeyError, match="'stock_count' names no record type"):
        record_type_for(DOCUMENT_LINKS, "stock_count", record_types_of())
    with pytest.raises(KeyError, match="no stored word"):
        alias_of(DOCUMENT_LINKS, "sales.item")


def link_words(root: Path) -> set[tuple[str, str]]:
    """(file, word) for each literal the code writes to or asks of a file link's entity_type: `link(s, doc, "order", …)`,
    `DocumentLink(entity_type="order")`, `DocumentLink.entity_type == "order"`."""
    out = set()
    for p in sorted(root.rglob("*.py")):
        rel = str(p.relative_to(root.parent))
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call):
                name = n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", "")
                if name == "link" and len(n.args) >= 3 and isinstance(n.args[2], ast.Constant):
                    out.add((rel, n.args[2].value))
                if name in ("link", "DocumentLink"):
                    out |= {(rel, k.value.value) for k in n.keywords
                            if k.arg == "entity_type" and isinstance(k.value, ast.Constant)}
            elif isinstance(n, ast.Compare):
                sides = [n.left, *n.comparators]
                if any(ast.unparse(x).endswith("entity_type") and "DocumentLink" in ast.unparse(x) for x in sides):
                    out |= {(rel, c.value) for c in sides if isinstance(c, ast.Constant) and isinstance(c.value, str)}
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):  # DocumentLink.entity_type.in_([...])
            if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "in_" and \
                    ast.unparse(n.func.value).endswith("DocumentLink.entity_type"):
                out |= {(rel, e.value) for a in n.args if isinstance(a, ast.List | ast.Tuple) for e in a.elts
                        if isinstance(e, ast.Constant)}
    return out


def test_every_link_word_in_the_code_is_declared():
    words = link_words(APP)
    assert {w for _f, w in words} <= set(DOCUMENT_LINKS.aliases), sorted(words)
    assert {w for _f, w in words} == {"order", "transfer"}  # the scan finds them: not empty by accident


def test_the_link_word_scan_bites(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "x.py").write_text(
        "await link(s, 1, 'invoice', 2)\nDocumentLink(document_id=1, entity_type='shipment', entity_id=3)\n"
        "select(DocumentLink.id).where(DocumentLink.entity_type == 'count')\nlink(s, 1, kind, 2)\n"
        "link(s, 1, entity_type='receipt', entity_id=2)\nq.where('refund' == DocumentLink.entity_type)\n"
        "q.where(DocumentLink.entity_type != 'return')\nq.where(DocumentLink.entity_type.in_(['lot', 'item']))\n")
    assert {w for _f, w in link_words(tmp_path / "app")} == {
        "invoice", "shipment", "count", "receipt", "refund", "return", "lot", "item"}


# TABLE: the audit trail's and the outbox's table names.

def test_a_table_belongs_to_one_record_type_and_every_sales_table_is_a_record_s_or_named_as_not():
    types = record_types_of()
    by_table = tables_of(types)
    not_records = {m.__table__.name for m in NOT_RECORDS if hasattr(m.__table__, "name") and m.__table__.name in
                   {t.name for t in SalesBase.metadata.sorted_tables}}
    for ref in (AUDIT, OUTBOX):
        for t in SalesBase.metadata.sorted_tables:
            rt = record_type_for(ref, t.name, types, not_records)
            assert (rt is None) == (t.name not in by_table), t.name
    assert by_table["sales_orders"].key == "sales.order" and "sales_settings" not in by_table


def test_a_table_name_nobody_knows_is_refused_and_two_types_on_one_table_too():
    with pytest.raises(KeyError, match="neither a record type's nor listed"):
        record_type_for(AUDIT, "sales_nowhere", record_types_of())
    order = next(t for t in record_types_of() if t.key == "sales.order")
    from dataclasses import replace
    with pytest.raises(ValueError, match="is both sales.order and sales.copy"):
        tables_of([order, replace(order, key="sales.copy")])


def test_a_stored_ref_is_alias_with_words_or_table_without():
    with pytest.raises(ValueError):
        StoredRef("t", "c", ALIAS)
    with pytest.raises(ValueError):
        StoredRef("t", "c", TABLE, aliases={"x": "y.z"})
    with pytest.raises(ValueError):
        StoredRef("t", "c", "word")


# Every model module is imported by app.models (F0.1c note): a model in a module nobody imports escapes the guards.

def unimported(modules: set[str], init: str) -> set[str]:
    """The model modules `init` (app/models/__init__.py) does not import (`from app.models import x`)."""
    imported = {a.name for n in ast.walk(ast.parse(init)) if isinstance(n, ast.ImportFrom) and n.module == "app.models"
                for a in n.names}
    return modules - imported


def test_every_model_module_is_imported_by_app_models():
    modules = {m.name for m in pkgutil.iter_modules(app.models.__path__)}
    assert {"orders", "stock", "payments"} <= modules
    assert unimported(modules, Path(app.models.__file__).read_text(encoding="utf-8")) == set()


def test_a_model_module_left_out_is_caught():
    init = "from app.models import config  # noqa\nfrom app.models import orders  # noqa\n"
    assert unimported({"config", "orders", "returns"}, init) == {"returns"}
    assert unimported({"config", "orders"}, init) == set()
