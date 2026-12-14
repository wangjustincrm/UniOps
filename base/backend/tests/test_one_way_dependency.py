"""The base stands alone (from Sales' tests/platform/test_one_way_dependency.py): uniops_base imports nothing of a
module built on it — no `app…`, no `tests…` — and names no business. Each rule has its positive half, so an empty
result is not an accident of a broken walk."""
import ast
from pathlib import Path

BASE = Path(__file__).resolve().parents[1] / "uniops_base"
FORBIDDEN_ROOTS = ("app", "tests")


def outside_imports(source: str, module: str) -> list[str]:
    """Every import of a module built on the base; `module` is the file's dotted name (for relative imports)."""
    found = []
    for node in ast.walk(ast.parse(source)):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = module.split(".")[: -node.level]
                names = [".".join(base + ([node.module] if node.module else []))]
            else:
                names = [node.module or ""]
        found += [n for n in names if n.split(".")[0] in FORBIDDEN_ROOTS]
    return found


def _modules():
    for p in sorted(BASE.rglob("*.py")):
        rel = p.relative_to(BASE.parent).with_suffix("")
        yield p, ".".join(rel.parts)


def test_the_base_imports_no_module_built_on_it():
    files = list(_modules())
    assert len(files) >= 40, "the walk found too few base modules — is the path right?"
    offenders = {mod: bad for p, mod in files if (bad := outside_imports(p.read_text(), mod))}
    assert offenders == {}


def test_the_checker_catches_what_it_must():
    assert outside_imports("from app.domain.status import X", "uniops_base.x") == ["app.domain.status"]
    assert outside_imports("import app.core.config", "uniops_base.x") == ["app.core.config"]
    assert outside_imports("from tests.conftest import Widget", "uniops_base.x") == ["tests.conftest"]
    assert outside_imports("from . import errors", "uniops_base.x") == []
    assert outside_imports("from uniops_base.errors import BusinessError", "uniops_base.x") == []
    assert outside_imports("import sqlalchemy", "uniops_base.x") == []


def test_no_business_names_in_the_base():
    """No module, partner, order, document-type or switch names: they are passed in by the module that uses the base."""
    forbidden = ("sales", "SALES_", "sales-api", "orders_", "radiant", "shopify", "truecommerce", "940", "epms")
    hits = {}
    for p, mod in _modules():
        text = p.read_text().lower()
        found = [w for w in forbidden if w.lower() in text]
        if found:
            hits[mod] = found
    assert hits == {}
