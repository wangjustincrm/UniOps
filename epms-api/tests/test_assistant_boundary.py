"""The assistant's brain gets its data through services/assistant_port and nothing else.

Read from the source of the files that move to assistant-api: what they import,
and which of them run statements on a session. Everything still reached past the
port is listed in STILL_REACHED; the list must match exactly, so it can shrink
(take the line out) and never grow. It is empty when step 3.5 is done.
"""
import ast
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "app"

# The files that move.
BRAIN = (
    "api/v1/assistant_chat.py",
    "services/answer_facts.py",
    "services/assistant_constants.py",
    "services/assistant_llm.py",
    "services/code_answers.py",
    "services/fact_replies.py",
    "services/next_step.py",
    "services/oa_guide.py",
    "services/period_words.py",
    "services/query_conditions.py",
    "services/question_routes.py",
    "services/reply_language.py",
    "services/rule_verdicts.py",
)

# What the brain may import: itself, the port, and code with no data behind it
# (the shared query package under its EPMS names, dates, settings, the login).
ALLOWED = {f"app.{p[:-3].replace('/', '.')}" for p in BRAIN} | {
    "app.services.assistant_port",
    "app.core.config",
    "app.core.deps",
    "app.core.display_dates",
    "app.core.doc_numbers",
    "app.core.ontology",
    "app.core.plant_time",
    "app.services.controlled_query",
}

_SESSION_CALLS = {"execute", "scalar", "scalars", "get", "begin_nested", "rollback", "commit"}


def _module(node) -> list[str]:
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    if not isinstance(node, ast.ImportFrom) or not node.module:
        return []
    out = []
    for a in node.names:
        full = f"{node.module}.{a.name}"
        path = APP.parent / (full.replace(".", "/") + ".py")
        package = APP.parent / full.replace(".", "/")
        out.append(full if path.exists() or package.is_dir() else node.module)
    return out


def reached(rel: str) -> set[str]:
    """What a brain file reaches past the port."""
    tree = ast.parse((APP / rel).read_text(encoding="utf-8"))
    out: set[str] = set()
    for node in ast.walk(tree):
        for name in _module(node):
            if name.split(".")[0] == "app" and name not in ALLOWED:
                out.add(name)
            elif name.split(".")[0] == "sqlalchemy":
                out.add("sqlalchemy")
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "db"
                and node.func.attr in _SESSION_CALLS):
            out.add(f"db.{node.func.attr}()")
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "cq"
                and node.func.attr in ("execute", "near_document_numbers")):
            out.add(f"cq.{node.func.attr}()")
    return out


STILL_REACHED: dict[str, set[str]] = {
    "api/v1/assistant_chat.py": {
        "app.api.v1.assistant_preflight",
        "app.api.v1.assistant_query",
        "app.core.access_scope",
        "app.crud.dashboard",
        "app.crud.gr_report",
        "app.models.pr",
        "app.services.budget_variance",
        "app.services.caller_view",
        "app.services.doc_type_guide",
        "app.services.document_chain",
        "app.services.guide_view",
        "app.services.marked_view",
        "app.services.page_document",
        "app.services.plan_view",
        "app.services.po_action_check",
        "app.services.producible_view",
        "app.services.report_lineage",
        "app.services.rule_registry",
        "app.services.workflow_view",
        "db.execute()",
        "sqlalchemy",
    },
    "services/answer_facts.py": {
        "app.api.v1.pa",
        "app.core.access_scope",
        "app.core.prepayment_cap",
        "app.models.pa",
        "app.services.po_match_view",
        "db.begin_nested()",
        "db.execute()",
        "sqlalchemy",
    },
    "services/assistant_llm.py": {
        "app.db.session",
        "app.models.assistant_usage",
        "app.services.rule_registry",
    },
    "services/code_answers.py": {
        "app.crud.invoice",
        "app.services.document_chain",
        "app.services.rule_registry",
    },
    "services/fact_replies.py": {
        "app.models.approval",
        "app.models.user",
        "app.services.document_chain",
        "app.services.rule_registry",
        "db.begin_nested()",
        "db.execute()",
        "sqlalchemy",
    },
    "services/next_step.py": {
        "app.models.task",
        "app.models.user",
        "db.execute()",
        "sqlalchemy",
    },
    "services/oa_guide.py": {
        "app.services.rule_registry",
    },
    "services/question_routes.py": {
        "app.services.rule_registry",
    },
    "services/rule_verdicts.py": {
        "app.services.rule_registry",
    },
}


@pytest.mark.parametrize("rel", BRAIN)
def test_the_brain_reaches_nothing_new_past_the_port(rel):
    now, listed = reached(rel), STILL_REACHED.get(rel, set())
    assert not now - listed, f"{rel}: ask assistant_port instead of {sorted(now - listed)}"
    assert not listed - now, f"{rel}: no longer reached, take off the list: {sorted(listed - now)}"


def test_the_list_names_only_brain_files():
    assert set(STILL_REACHED) <= set(BRAIN)


def test_the_check_sees_a_lazy_import_and_a_session_call(tmp_path, monkeypatch):
    (tmp_path / "x.py").write_text(
        "async def f(db):\n"
        "    from app.models.user import User\n"
        "    import sqlalchemy as sa\n"
        "    await db.execute(sa.select(User))\n"
        "    return await cq.execute(db, {}, {})\n", encoding="utf-8")
    monkeypatch.setitem(globals(), "APP", tmp_path)
    assert reached("x.py") == {"app.models.user", "sqlalchemy", "db.execute()", "cq.execute()"}
