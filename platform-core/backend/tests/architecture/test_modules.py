"""Module boundaries (CLASS_STRUCTURE §1.2, D0-1): a module imports another module only through its ``contracts``
package, only along an edge listed in MODULES, and the edges form no cycle. Plus the negative controls."""

from __future__ import annotations

from collections.abc import Mapping
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from .layer_guard import dynamic_imports, imports_of, module_name
from .test_layers import BACKEND, _plant

# module → the modules whose contracts it may use. A new module or a new edge is a reviewed line here.
MODULES: dict[str, set[str]] = {"catalog": set(), "notes": {"catalog"}, "requests": {"catalog"}, "sales": set()}


def module_problems(root: Path, modules: Mapping[str, set[str]]) -> list[str]:
    problems = []
    try:
        tuple(TopologicalSorter(modules).static_order())
    except CycleError as exc:
        problems.append(f"cycle: {' -> '.join(exc.args[1])}")
    found = {p.name for p in (root / "modules").iterdir() if p.is_dir() and p.name != "__pycache__"}
    problems += [f"undeclared module: {m}" for m in sorted(found - set(modules))]
    problems += [f"declared module missing: {m}" for m in sorted(set(modules) - found)]
    for f in sorted((root / "modules").rglob("*.py")):
        parts = f.relative_to(root / "modules").parts
        if len(parts) < 2:
            continue  # modules/__init__.py
        own, rel = parts[0], f.relative_to(root)
        problems += [f"{rel}:{line}: dynamic import" for line in dynamic_imports(f)]
        for target, line in imports_of(f, module_name(f, root), f.name == "__init__.py"):
            if target == "modules":
                problems.append(f"{rel}:{line}: imports the modules package")
            if not target.startswith("modules."):
                continue
            other, *rest = target.split(".")[1:]
            if other == own:
                continue
            if other not in modules.get(own, set()):
                problems.append(f"{rel}:{line}: {own} uses {other}, an edge MODULES does not list")
            elif rest[:1] != ["contracts"]:
                problems.append(f"{rel}:{line}: {own} imports {target}, not modules.{other}.contracts")
    return problems


def test_modules_use_each_other_only_through_contracts():
    problems = module_problems(BACKEND, MODULES)
    assert problems == [], "\n".join(problems)


def test_the_listed_edges_are_used():
    """An edge nobody uses is removed, so MODULES stays the true picture."""
    used = {(f.relative_to(BACKEND / "modules").parts[0], t.split(".")[1])
            for f in (BACKEND / "modules").rglob("*.py") if len(f.relative_to(BACKEND / "modules").parts) > 1
            for t, _ in imports_of(f, module_name(f, BACKEND), f.name == "__init__.py") if t.startswith("modules.")}
    assert {(a, b) for a, b in used if a != b} == {(a, b) for a, bs in MODULES.items() for b in bs}


def test_negative_control_planted_violations_are_reported(tmp_path):
    _plant(tmp_path, {
        "modules/__init__.py": "",
        "modules/a/__init__.py": "", "modules/a/contracts/__init__.py": "X = 1\n",
        "modules/a/domain.py": "from modules.b.contracts import Y\n",
        "modules/b/__init__.py": "", "modules/b/contracts/__init__.py": "Y = 1\n",
        "modules/b/ok.py": "from modules.a.contracts import X\n",
        "modules/b/deep.py": "def f():\n    from modules.a.domain import Z\n",
        "modules/c/__init__.py": "from ..a.contracts import X\n",
    })
    problems = "\n".join(module_problems(tmp_path, {"a": set(), "b": {"a"}}))
    for expected in ("undeclared module: c", "a uses b, an edge MODULES does not list",
                     "b imports modules.a.domain, not modules.a.contracts", "c uses a, an edge MODULES does not list"):
        assert expected in problems, problems
    assert "ok.py" not in problems
    assert any(p.startswith("cycle:") for p in module_problems(tmp_path, {"a": {"b"}, "b": {"a"}, "c": {"a"}}))
