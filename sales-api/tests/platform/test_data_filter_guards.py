"""What the data filter cannot see is listed here, each with why (platform/data_filter.py). A new one fails until it is
classified:

- every UPDATE / DELETE / INSERT statement built in app/ — an ORM one (on a mapped class: the filter adds its criteria)
  or a Core one (on a `__table__` or a Table: no entity, no criteria — reviewed, and why it is right);
- every session opened outside a unit of work (it has no data scope: WARN today, refused in F5.2);
- `integrity()` (every filter off) never used from api/ — a route is a person's request;
- no `Session.merge` (it would put a row in the identity map past the filter).
"""
from __future__ import annotations

import ast
from pathlib import Path

import app as package

ROOT = Path(package.__path__[0])
DML = {"update", "delete", "insert"}
OPENERS = {"AsyncSessionLocal", "session_factory", "_session_factory", "factory", "sessions", "_factory"}

ORM, CORE = "orm", "core"
# (file, function, what) → (kind, why)
STATEMENTS = {
    ("integrations/epms_tasks.py", "raise_problem", "t"): (CORE, "EPMS's shared tasks table: not a Sales record"),
    ("integrations/epms_tasks.py", "resolve_problem", "self.t"): (CORE, "EPMS's shared tasks table: not a Sales record"),
    ("platform/audit.py", "_after_flush", "self.model.__table__"): (CORE, "INSERT of audit rows: an insert filters nothing"),
    ("platform/jobs.py", "_claim", "m"): (ORM, "the run table: not a record type"),
    ("platform/jobs.py", "_beat", "m"): (ORM, "the run table: not a record type"),
    ("platform/tree.py", "move", "model"): (ORM, "the subtree's paths, under integrity(): every node below moves"),
    ("platform/tree.py", "rebuild_paths", "t"): (CORE, "path/depth repair of every node, under integrity()"),
    ("platform/views.py", "set_default", "m"): (ORM, "saved views: a person's own, not a record type"),
    ("scripts/import_zoho_history.py", "cancel_writes", "OutboxRecord"): (ORM, "a script, SYSTEM actor (unrestricted)"),
    ("scripts/import_zoho_history.py", "cancel_writes", "Shipment"): (ORM, "a script, SYSTEM actor (unrestricted)"),
    ("scripts/redact_card_documents.py", "redact_one", "Document.__table__"): (CORE, "a script, SYSTEM actor: every row"),
    ("scripts/start_orders_from.py", "_delete", "model"): (ORM, "a script, SYSTEM actor (unrestricted)"),
    ("scripts/start_orders_from.py", "run", "DocumentLink"): (ORM, "a script, SYSTEM actor (unrestricted)"),
    ("services/config/customer_tree.py", "_file_order", "Order"): (ORM, "filing bookkeeping, under integrity()"),
    ("services/intake/cycle.py", "on_closed", "t"): (CORE, "the job's own connection row: cursor and run state"),
    ("services/intake/amazon_intake.py", "_advance", "Connection"): (ORM, "the job's own connection cursor (SYSTEM)"),
    ("services/intake/gateway_base.py", "_advance", "Connection"): (ORM, "the job's own connection cursor (SYSTEM)"),
    ("services/intake/gateway_intake.py", "_details_failed", "G"): (CORE, "a gateway row's fetch bookkeeping (SYSTEM)"),
    ("services/intake/shopify_intake.py", "run_pass", "Connection"): (ORM, "the job's own connection cursor (SYSTEM)"),
    ("services/inventory/stock_counts.py", "_run_undo", "StockMove"): (ORM, "a count's undo, under integrity(): every move it made"),
}
# (file, function) → why a session is opened there outside a unit of work
SESSIONS = {
    ("core/deps.py", "named"): "a person's name from EPMS's users table: not a Sales record",
    ("db/session.py", "get_session"): "the plain session dependency: /health/db's SELECT 1 only",
    ("main.py", "lifespan"): "the feature switches at startup: the settings table",
    ("platform/uow.py", "__aenter__"): "the unit of work itself: it sets the data scope (context_for)",
    ("services/config/features.py", "watch"): "the feature switches: the settings table",
    ("services/config/log_levels.py", "watch"): "the log levels: the settings table",
    ("services/system/audit_logs.py", "save"): "the audit log store: inserts only",
    ("services/system/principals.py", "status"): "a person's status from EPMS's users table",
    ("services/system/security_log.py", "save"): "a security event: an insert, in its own transaction",
    ("services/system/security_log.py", "log_startup"): "the startup switches: an insert",
}


def _name(f: ast.AST) -> str:
    return f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")


def scan(source: str, rel: str) -> tuple[set, set, list[str]]:
    tree = ast.parse(source)
    imported = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                and n.module and n.module.startswith("sqlalchemy") for a in n.names}
    stmts, sessions, merges, stack = set(), set(), [], []

    class V(ast.NodeVisitor):
        def visit_FunctionDef(self, n):
            stack.append(n.name)
            self.generic_visit(n)
            stack.pop()
        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Call(self, n):
            nm = _name(n.func)
            qualified = isinstance(n.func, ast.Attribute) and getattr(n.func.value, "id", "") in ("sa", "sqlalchemy")
            where = stack[-1] if stack else "-"
            if nm in DML and n.args and (qualified or (isinstance(n.func, ast.Name) and nm in imported)):
                stmts.add((rel, where, ast.unparse(n.args[0])))
            if nm in OPENERS and not n.args and not n.keywords:
                sessions.add((rel, where))
            if nm == "merge" and isinstance(n.func, ast.Attribute):
                merges.append(f"{rel}:{n.lineno}")
            self.generic_visit(n)
    V().visit(tree)
    return stmts, sessions, merges


def _all() -> tuple[set, set, list[str]]:
    stmts, sessions, merges = set(), set(), []
    for p in sorted(ROOT.rglob("*.py")):
        s, o, m = scan(p.read_text(), p.relative_to(ROOT).as_posix())
        stmts |= s
        sessions |= o
        merges += m
    return stmts, sessions, merges


def test_every_write_statement_is_classified():
    stmts, _, _ = _all()
    assert stmts == set(STATEMENTS), (sorted(stmts - set(STATEMENTS)), sorted(set(STATEMENTS) - stmts))
    assert all(kind in (ORM, CORE) and why.strip() for kind, why in STATEMENTS.values())


def test_every_session_opened_outside_a_unit_of_work_is_classified():
    _, sessions, _ = _all()
    assert sessions == set(SESSIONS), (sorted(sessions - set(SESSIONS)), sorted(set(SESSIONS) - sessions))


def test_no_session_merge():
    assert _all()[2] == []


def test_integrity_is_never_used_from_a_route():
    used = [p.relative_to(ROOT).as_posix() for p in (ROOT / "api").rglob("*.py") if "integrity" in p.read_text()]
    assert used == []


def test_the_scan_sees_what_it_must():
    src = ("from sqlalchemy import update, delete\nimport sqlalchemy as sa\n"
           "async def f(s):\n    await s.execute(update(T.__table__))\n    await s.execute(sa.delete(M))\n"
           "    async with session_factory() as x: pass\n    x.merge(o)\n    d.update(a)\n")
    stmts, sessions, merges = scan(src, "x.py")
    assert stmts == {("x.py", "f", "T.__table__"), ("x.py", "f", "M")}  # a dict's .update is not a statement
    assert sessions == {("x.py", "f")} and merges == ["x.py:7"]
