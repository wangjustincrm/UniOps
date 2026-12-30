"""What this service may hold: the assistant's code, as epms-api still has it, and no data."""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EPMS = ROOT.parent / "epms-api"

# Until epms-api's copy is taken out, the two are the same file: change both.
SAME = (
    "app/api/v1/assistant_chat.py", "app/api/v1/assistant_saved.py", "app/core/display_dates.py",
    "app/models/assistant_saved_question.py", "app/models/assistant_usage.py",
    "app/services/answer_facts.py", "app/services/assistant_constants.py", "app/services/assistant_export.py",
    "app/services/assistant_llm.py", "app/services/assistant_words.py", "app/services/code_answers.py",
    "app/services/fact_replies.py", "app/services/next_step.py", "app/services/oa_guide.py",
    "app/services/period_words.py", "app/services/query_conditions.py", "app/services/question_routes.py",
    "app/services/reply_language.py", "app/services/rule_book.py", "app/services/rule_verdicts.py",
    "app/services/xlsx_text.py",
)
# The assistant's own two tables, and the health of the process.
MAY_USE_SQL = {"app/api/v1/assistant_saved.py", "app/services/assistant_port.py", "app/db/base.py",
               "app/db/session.py", "app/core/deps.py", "app/models/assistant_saved_question.py",
               "app/models/assistant_usage.py"}


@pytest.mark.skipif(not EPMS.exists(), reason="epms-api is not mounted")
@pytest.mark.parametrize("rel", SAME)
def test_the_same_file_as_in_epms_api(rel):
    assert (ROOT / rel).read_text(encoding="utf-8") == (EPMS / rel).read_text(encoding="utf-8")


@pytest.mark.parametrize("path", sorted((ROOT / "app").rglob("*.py")), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_only_its_own_tables_are_read_with_sql(path):
    rel = path.relative_to(ROOT).as_posix()
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported = {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
        a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert "sqlalchemy" not in imported or rel in MAY_USE_SQL
    assert "uniops_authz" not in imported


def test_no_rule_card_and_no_ontology_file_is_kept_here():
    assert not [p for p in (ROOT / "app").rglob("*") if p.suffix in (".yaml", ".yml")]
