"""The layer guard (CORE_DESIGN §3): reads LAYERS from _layers.py and walks every platform file with ast.

Collects every import (top level, inside functions and TYPE_CHECKING blocks alike; no exemption) and
reports: an imported platform rank >= the importer's rank (siblings included); an unmapped platform file;
a deep import into another package instead of its __init__ (bootstrap may import <pkg>.api); a platform
file importing a module (``modules``); and import cycles.
"""

from __future__ import annotations

import ast
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Table:
    root: str
    layers: Mapping[str, str]
    api_rank: str
    bootstrap: str
    unranked: frozenset[str]
    rank_key: object  # callable(rank) -> sortable


def module_name(path: Path, src_root: Path) -> str:
    rel = path.relative_to(src_root).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def package_of(module: str, table: Table) -> str | None:
    best = None
    for pkg in table.layers:
        if module == pkg or module.startswith(pkg + "."):
            if best is None or len(pkg) > len(best):
                best = pkg
    return best


def rank_of(module: str, table: Table) -> str | None:
    pkg = package_of(module, table)
    if pkg is None:
        return None
    if module == pkg + ".api" or module.startswith(pkg + ".api."):
        return table.api_rank
    return table.layers[pkg]


def imports_of(path: Path, module: str, is_package: bool) -> list[tuple[str, int]]:
    """Absolute module names imported by a file, with line numbers (relative imports resolved)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    base = module if is_package else module.rpartition(".")[0]
    out: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.extend((alias.name, node.lineno) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = base.split(".")
                anchor = ".".join(parts[: len(parts) - (node.level - 1)]) if node.level > 1 else base
                target = f"{anchor}.{node.module}" if node.module else anchor
            else:
                target = node.module or ""
            out.append((target, node.lineno))
            for alias in node.names:  # "from pkg import sub" may name a submodule
                out.append((f"{target}.{alias.name}", node.lineno))
    return out


def dynamic_imports(path: Path) -> list[int]:
    """Lines calling importlib.import_module / import_module / __import__: invisible to the rank check."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
            if name in ("__import__", "import_module"):
                lines.append(node.lineno)
    return lines


def calls_of(path: Path, func_name: str) -> list[int]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
            if name == func_name:
                out.append(node.lineno)
    return out


def string_constants(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def check_layers(src_root: Path, table: Table) -> list[str]:
    problems: list[str] = []
    files = sorted((src_root / table.root.replace(".", "/")).rglob("*.py"))
    known = {module_name(f, src_root) for f in files}
    graph: dict[str, set[str]] = {}
    for f in files:
        mod = module_name(f, src_root)
        is_pkg = f.name == "__init__.py"
        rel = f.relative_to(src_root)
        importer_pkg = package_of(mod, table)
        if importer_pkg is None:
            if mod not in table.unranked:
                problems.append(f"unmapped: {rel} ({mod}) has no rank in LAYERS")
                continue
        importer_rank = rank_of(mod, table) if importer_pkg else None
        for line in dynamic_imports(f):
            problems.append(f"{rel}:{line}: dynamic import (importlib/__import__) bypasses the layer guard")
        for target, line in imports_of(f, mod, is_pkg):
            if target == "modules" or target.startswith("modules."):
                problems.append(f"{rel}:{line}: platform imports a module ({target})")
                continue
            if not (target == table.root or target.startswith(table.root + ".")):
                continue
            if target not in known:  # "from pkg import Name": the Name entry is not a module
                continue
            if importer_pkg is None:
                problems.append(f"{rel}:{line}: unranked file imports {target}")
                continue
            target_pkg = package_of(target, table)
            if target_pkg is None:
                if target != table.root:  # the bare root re-exports nothing; anything else must be ranked
                    problems.append(f"{rel}:{line}: imports unranked {target}")
                continue
            graph.setdefault(mod, set()).add(target)
            if target_pkg == importer_pkg and rank_of(target, table) == importer_rank:
                continue  # inside one package anything goes (cycles are checked below)
            target_rank = rank_of(target, table)
            if table.rank_key(target_rank) >= table.rank_key(importer_rank):  # type: ignore[operator]
                kind = "sibling" if target_rank == importer_rank else "upward"
                problems.append(f"{rel}:{line}: {kind} import {mod} [{importer_rank}] -> {target} [{target_rank}]")
                continue
            if target != target_pkg:  # public-API rule: only a package's __init__
                allowed = importer_pkg == table.bootstrap and target == target_pkg + ".api"
                if not allowed:
                    problems.append(f"{rel}:{line}: deep import {mod} -> {target} (import from {target_pkg})")
    problems.extend(_cycles(graph))
    return problems


def _cycles(graph: dict[str, set[str]]) -> list[str]:
    """Tarjan's strongly connected components over module imports; a component > 1 is a cycle."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    out: list[str] = []
    counter = [0]

    def strong(v: str) -> None:
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in graph.get(v, ()):
            if w == v:
                continue
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                out.append("cycle: " + " -> ".join(sorted(comp)))

    for v in sorted(graph):
        if v not in index:
            strong(v)
    return out
