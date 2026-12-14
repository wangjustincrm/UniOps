"""Architecture guard (CORE_DESIGN §3, TST-07) and its negative control."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from platform_core import _layers

from .layer_guard import Table, calls_of, check_layers, string_constants

BACKEND = Path(__file__).resolve().parents[2]
TABLE = Table(root=_layers.ROOT, layers=_layers.LAYERS, api_rank=_layers.API_RANK, bootstrap=_layers.BOOTSTRAP,
              unranked=_layers.UNRANKED_FILES, rank_key=_layers.rank_key)


def test_platform_respects_the_layers():
    problems = check_layers(BACKEND, TABLE)
    assert problems == [], "\n".join(problems)


def test_the_guard_actually_walked_the_platform():
    files = list((BACKEND / "platform_core").rglob("*.py"))
    assert len(files) > 30
    assert set(TABLE.layers.values()) == {"0.1", "1.1", "2.1", "3.2", "3.5", "4.1", "4.2", "4.3", "6.1", "6.2", "8.1",
                                         "8.3"}


def test_rank_order_compares_number_then_letter():
    key = _layers.rank_key
    assert key("9.2a") < key("9.2b") < key("9.3") < key("10.1") and key("2.1") < key("3.2") < key("8.2")


def _plant(root: Path, files: dict[str, str]) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(body))
    return root


PLANTED = {
    "platform_core/__init__.py": "",
    "platform_core/_layers.py": "",
    "platform_core/kernel/__init__.py": "",
    "platform_core/kernel/clock.py": """
        def later():
            from platform_core.data import UnitOfWork   # upward, hidden inside a function
    """,
    "platform_core/records/__init__.py": "",
    "platform_core/records/a.py": "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from ..data import x\n",
    "platform_core/data/__init__.py": "",
    "platform_core/data/uow.py": "from platform_core.kernel.clock import later  # deep import\n",
    "platform_core/data/one.py": "from . import two\n",
    "platform_core/data/two.py": "from . import one\n",
    "platform_core/auditing/__init__.py": "import modules.crm\nfrom platform_core.history import x\n",
    "platform_core/history/__init__.py": "from platform_core.auditing import y   # sibling at 3.2\n",
    "platform_core/stray/__init__.py": "",
    "platform_core/kernel/dyn.py": "import importlib\nm = importlib.import_module('platform_core.data')\n",
}
PLANTED_LAYERS = {**_layers.LAYERS, "platform_core.history": "3.2"}


def planted_problems(tmp_path: Path) -> list[str]:
    root = _plant(tmp_path, PLANTED)
    table = Table(root="platform_core", layers=PLANTED_LAYERS, api_rank="8.2", bootstrap="platform_core.bootstrap",
                  unranked=frozenset({"platform_core", "platform_core._layers"}), rank_key=_layers.rank_key)
    return check_layers(root, table)


def test_negative_control_the_guard_catches_planted_violations(tmp_path):
    problems = "\n".join(planted_problems(tmp_path))
    expected = [
        "upward import platform_core.kernel.clock [0.1] -> platform_core.data [2.1]",
        "upward import platform_core.records.a [1.1] -> platform_core.data [2.1]",       # TYPE_CHECKING: no exemption
        "deep import platform_core.data.uow -> platform_core.kernel.clock",
        "sibling import platform_core.auditing [3.2] -> platform_core.history [3.2]",
        "sibling import platform_core.history [3.2] -> platform_core.auditing [3.2]",
        "platform imports a module (modules.crm)",
        "unmapped: platform_core/stray/__init__.py",
        "cycle: platform_core.data.one -> platform_core.data.two",
        "kernel/dyn.py:2: dynamic import",
    ]
    missing = [e for e in expected if e not in problems]
    assert not missing, f"guard missed {missing}\n--- reported ---\n{problems}"


@pytest.mark.xfail(strict=True, reason="negative control: the guard must FAIL on the planted tree")
def test_negative_control_guard_fails_on_planted_tree(tmp_path):
    assert planted_problems(tmp_path) == []


def test_no_zone_less_date_sql_in_platform_source():
    """The ast/text half of the time guard: no `::date` cast or two-argument date_trunc in platform code."""
    offenders = []
    for f in (BACKEND / "platform_core").rglob("*.py"):
        src = f.read_text(encoding="utf-8")
        if "::date" in src.replace('"::date"', "") or "func.date(" in src:
            offenders.append(str(f.relative_to(BACKEND)))
    assert offenders == []


# Every caller of data.unscoped() (the reviewed opt-out from statement filters, §4.4 Statement coverage).
UNSCOPED_CALLERS = {
    "platform_core/services/idempotency.py",  # SET LOCAL lock_timeout: a setting, reads no table
    "tests/data/test_scope.py",  # the admission beside the raw-SQL refusal
    "tests/spikes/test_spike1_uow_filter.py",
    "tests/spikes/test_review_regressions.py",
}
MARKER_HOME = "platform_core/data/markers.py"


def unscoped_callers(root: Path) -> set[str]:
    out = set()
    for f in root.rglob("*.py"):
        rel = str(f.relative_to(root))
        if ".venv" in rel or rel == MARKER_HOME or rel.startswith("tests/architecture/"):
            continue
        if calls_of(f, "unscoped"):
            out.add(rel)
    return out


def test_only_domain_data_filters_claims_the_filter_suspension_token():
    callers = set()
    for f in BACKEND.rglob("*.py"):
        rel = str(f.relative_to(BACKEND))
        if ".venv" in rel or rel in (MARKER_HOME, "platform_core/data/__init__.py") or rel.startswith("tests/architecture/"):
            continue
        if "claim_suspension_token" in f.read_text():
            callers.add(rel)
    assert callers == {"platform_core/domain/data_filters.py"}


def test_unscoped_callers_are_listed():
    assert unscoped_callers(BACKEND) == UNSCOPED_CALLERS


def test_bypass_option_names_appear_only_in_the_marker_module():
    offenders = [str(f.relative_to(BACKEND)) for f in (BACKEND / "platform_core").rglob("*.py")
                 if str(f.relative_to(BACKEND)) != MARKER_HOME
                 and string_constants(f) & {"platform_integrity", "platform_unscoped"}]
    assert offenders == []


def test_negative_control_unlisted_unscoped_caller_is_found(tmp_path):
    _plant(tmp_path, {"platform_core/data/markers.py": "def unscoped(s, r): return s\n",
                      "platform_core/kernel/sneaky.py": "from x import unscoped\nunscoped(1, 'r')\n"})
    assert unscoped_callers(tmp_path) == {"platform_core/kernel/sneaky.py"}
