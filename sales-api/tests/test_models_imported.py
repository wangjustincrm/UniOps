"""Every module in app/models is imported by app/models/__init__.py (F0.1c review): a model in a module nobody imports
is not mapped when the app starts, so the classification guard (tests/test_record_types.py) and the startup check
would never see it."""
from __future__ import annotations

import ast
import pkgutil
from pathlib import Path

import app.models

INIT = Path(app.models.__file__)


def not_imported(init_source: str, modules: set[str]) -> set[str]:
    """Of `modules`, those that `init_source` does not import (`from app.models import x` or `import app.models.x`)."""
    imported: set[str] = set()
    for node in ast.walk(ast.parse(init_source)):
        if isinstance(node, ast.ImportFrom) and node.module == "app.models":
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("app.models."):
            imported.add(node.module.split(".")[2])
        elif isinstance(node, ast.Import):
            imported |= {a.name.split(".")[2] for a in node.names if a.name.startswith("app.models.")}
    return modules - imported


def test_every_model_module_is_imported_by_the_package():
    modules = {m.name for m in pkgutil.iter_modules([str(INIT.parent)])}
    assert modules, "no model modules found"
    assert not_imported(INIT.read_text(), modules) == set()


def test_a_module_left_out_is_named_and_one_imported_passes():
    source = "from app.models import config\nimport app.models.orders\n"
    assert not_imported(source, {"config", "orders", "forgotten"}) == {"forgotten"}
    assert not_imported(source, {"config", "orders"}) == set()
