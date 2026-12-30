"""Sales' permission definitions (app/core/permissions.py) against identity's seeded keys, as check_permission applies
them, and Sales' seed contributor (design F0.2, A12)."""
from __future__ import annotations

import re
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import deps
from app.core.permissions import SALES_PERMISSION_DEFINITIONS, SALES_PERMISSIONS
from app.core.seeds import SalesSeeds
from app.platform.seeds import SEED_CONTRIBUTORS, seed_plan
from app.services.config.features import DEFINITIONS as FEATURE_DEFINITIONS

IDENTITY = Path(__file__).resolve().parents[2] / "identity-api" / "alembic" / "versions"
SEED_FILES = ("0023_sales_perms.py", "0027_sales_settle.py", "0028_sales_customer_read.py", "0029_sales_customer_grants.py",
              "0030_sales_roles.py", "0031_sales_roles_trim.py", "0032_sales_operations_read.py")


def seeded_keys(sources: list[str]) -> dict[str, tuple[str, int]]:
    """Each Sales key an identity migration seeds → (label, sort): the `("sales.x", "Label", 150)` tuples."""
    out = {}
    for src in sources:
        for key, label, sort in re.findall(r'"(sales\.[a-z0-9_.]+)",\s*"([^"]+)",\s*(\d+)', src):
            out[key] = (label, int(sort))
    return out


def drift(code: dict[str, tuple[str, int]], seeded: dict[str, tuple[str, int]]) -> list[str]:
    problems = [f"{k}: in the code, not seeded in identity (ship an identity migration)" for k in sorted(code.keys() - seeded.keys())]
    problems += [f"{k}: seeded in identity, not in the code" for k in sorted(seeded.keys() - code.keys())]
    problems += [f"{k}: code says {code[k]}, identity {seeded[k]}" for k in sorted(code.keys() & seeded.keys()) if code[k] != seeded[k]]
    return problems


def code_keys() -> dict[str, tuple[str, int]]:
    return {d.key: (d.label, d.sort) for d in SALES_PERMISSION_DEFINITIONS}


def test_the_code_s_keys_are_identity_s_seeded_keys():
    seeded = seeded_keys([(IDENTITY / f).read_text() for f in SEED_FILES])
    assert len(seeded) == 12
    assert drift(code_keys(), seeded) == []


def test_drift_is_caught_both_ways():
    seeded = seeded_keys([(IDENTITY / f).read_text() for f in SEED_FILES])
    code = code_keys()
    assert drift({**code, "sales.security": ("Sales Security", 158)}, seeded) == [
        "sales.security: in the code, not seeded in identity (ship an identity migration)"]
    assert drift({k: v for k, v in code.items() if k != "sales.settle"}, seeded) == ["sales.settle: seeded in identity, not in the code"]
    assert drift({**code, "sales.read": ("View it", 150)}, seeded) == [
        "sales.read: code says ('View it', 150), identity ('View Sales', 150)"]


def test_no_other_identity_migration_names_a_sales_key():
    """Seeded by a tuple, a constant, a dict or SQL: any 'sales.<x>' in another identity migration is caught."""
    others = [p for p in sorted(IDENTITY.glob("*.py")) if p.name not in SEED_FILES]
    assert len(others) > 20  # the scan reads the real folder
    assert {p.name for p in others if re.search(r"""["']sales\.[a-z0-9_.]+""", p.read_text())} == set()


def test_the_tree_is_sound_every_key_but_read_hangs_from_read():
    assert SALES_PERMISSION_DEFINITIONS.validate(known_features={d.name for d in FEATURE_DEFINITIONS}) == []
    assert {d.key: d.parent for d in SALES_PERMISSION_DEFINITIONS} == {
        k: (None if k == "sales.read" else "sales.read") for k in SALES_PERMISSIONS}
    assert not any(d.external for d in SALES_PERMISSION_DEFINITIONS)  # no Sales key is for external principals yet


APP = Path(__file__).resolve().parents[1] / "app"
# Every "sales.<x>" string in the code is one of three things. check_permission denies an unknown key, so a misspelt or
# new permission key — however it is passed (a constant, a tuple, a positional argument) — must fail here first.
LOGGERS = {"sales.request", "sales.security", "sales.log_levels", "sales.features"}
LITERAL = re.compile(r"""["'](sales\.[a-z0-9_.]+)["']""")


def sales_literals(root: Path) -> set[str]:
    return {m for p in root.rglob("*.py") for m in LITERAL.findall(p.read_text(encoding="utf-8"))}


def test_every_sales_string_in_the_code_is_a_permission_a_record_type_or_a_logger():
    from app.platform.records import RECORD_TYPES
    import app.models  # noqa: F401 — every record type declared
    found = sales_literals(APP)
    assert {"sales.read", "sales.settle", "sales.order", "sales.security"} <= found  # the scan finds all three kinds
    assert not (SALES_PERMISSIONS & set(RECORD_TYPES)) and not (LOGGERS & (SALES_PERMISSIONS | set(RECORD_TYPES)))
    assert found - SALES_PERMISSIONS - set(RECORD_TYPES) - LOGGERS == set()


def test_the_literal_scan_bites(tmp_path):
    (tmp_path / "x.py").write_text('READ, CONFIG = "sales.read", "sales.confg"\nOwner(1, \'sales.invoice.mange\')\n')
    assert sales_literals(tmp_path) == {"sales.read", "sales.confg", "sales.invoice.mange"}


class _Held(set):
    calls: list[str]


@pytest.fixture
def identity(monkeypatch):
    """A fake identity: the keys held, system_admin holding every key (as packages/authz has_permission), and a log
    of each question asked."""
    held = _Held()
    held_calls: list[str] = []

    async def fake_has_permission(session, user_id, role, key):  # noqa: ARG001
        held_calls.append(key)
        return role == "system_admin" or key in held

    monkeypatch.setattr(deps, "has_permission", fake_has_permission)
    held.calls = held_calls
    return held


def _actor(**kw):
    return SimpleNamespace(**{"user_id": uuid.uuid4(), "role": "sales_operator", "name": "P", "is_system": False, **kw})


async def test_check_permission_needs_the_parent_too(identity):
    identity |= {"sales.order.operate"}
    assert not await deps.check_permission(None, _actor(), "sales.order.operate")
    identity |= {"sales.read"}
    assert await deps.check_permission(None, _actor(), "sales.order.operate")


async def test_a_narrow_key_is_held_through_its_broad_key_and_not_the_other_way(identity):
    """The clerk's keys (user 2026-12-14) are included in the operator's: whoever operates passes where they are asked,
    granted or not; holding the narrow key alone gives nothing of the broad one."""
    assert {d.key: d.included_in for d in SALES_PERMISSION_DEFINITIONS if d.included_in} == {
        "sales.order.create": ("sales.order.operate",), "sales.transfer.create": ("sales.transfer.manage",)}
    identity |= {"sales.read", "sales.order.operate"}
    assert await deps.check_permission(None, _actor(), "sales.order.create")
    assert not await deps.check_permission(None, _actor(), "sales.transfer.create")  # only its own broad key includes it
    clerk = _Held({"sales.read", "sales.order.create", "sales.transfer.create"})
    identity.clear()
    identity |= clerk
    assert await deps.check_permission(None, _actor(), "sales.order.create")
    assert await deps.check_permission(None, _actor(), "sales.transfer.create")
    assert not await deps.check_permission(None, _actor(), "sales.order.operate")
    assert not await deps.check_permission(None, _actor(), "sales.transfer.manage")
    identity.clear()
    identity |= {"sales.order.operate"}  # the broad key without sales.read counts for nothing, nor does what it includes
    assert not await deps.check_permission(None, _actor(), "sales.order.create")


async def test_check_permission_denies_an_unknown_key_and_an_external_principal(identity):
    identity |= {"sales.read", "sales.nope"}
    assert await deps.check_permission(None, _actor(), "sales.read")
    assert not await deps.check_permission(None, _actor(), "sales.nope")
    assert not await deps.check_permission(None, _actor(external=True), "sales.read")  # no Sales key is external


async def test_check_permission_denies_a_key_whose_feature_is_off(identity, monkeypatch):
    from app.platform.permissions import PermissionDefinition
    monkeypatch.setitem(SALES_PERMISSION_DEFINITIONS._defs, "sales.preview",
                        PermissionDefinition("sales.preview", "Preview", "sales", parent="sales.read",
                                             requires_feature="SALES_SCHEDULER_ENABLED"))
    identity |= {"sales.read", "sales.preview"}
    monkeypatch.setattr(deps, "_feature_on", lambda name: False)
    assert not await deps.check_permission(None, _actor(), "sales.preview")
    monkeypatch.setattr(deps, "_feature_on", lambda name: name == "SALES_SCHEDULER_ENABLED")
    assert await deps.check_permission(None, _actor(), "sales.preview")


def test_sales_seeds_declare_its_permissions_record_types_and_settings():
    assert "sales" in SEED_CONTRIBUTORS and isinstance(SEED_CONTRIBUTORS.get("sales"), SalesSeeds)
    plan = seed_plan([SEED_CONTRIBUTORS.get("sales")])
    by_kind: dict[str, list[str]] = {}
    for i in plan:
        by_kind.setdefault(i.kind, []).append(i.key)
    assert by_kind["permission"] == ["sales.read", "sales.order.operate", "sales.file.retry", "sales.transfer.manage",
                                     "sales.inventory.adjust", "sales.invoice.manage", "sales.config", "sales.settle",
                                     "sales.customer.read", "sales.order.create", "sales.transfer.create",
                                     "sales.operations.read"]
    assert "sales.order" in by_kind["record_type"] and "sales.lot" in by_kind["record_type"]
    assert any(k.startswith("feature.") for k in by_kind["setting"])


async def test_system_admin_is_denied_an_undefined_key_and_granted_a_defined_one(identity):
    """system_admin passes every key in identity, but a key Sales does not define is refused before identity is asked:
    a typo in the code is a 403 for everyone — test_every_sales_string_in_the_code_is_… keeps that from shipping."""
    admin = _actor(role="system_admin")
    assert await deps.check_permission(None, admin, "sales.settle")
    assert not await deps.check_permission(None, admin, "sales.setle")


async def test_identity_is_asked_once_per_key_in_a_unit_s_session(identity):
    identity |= {"sales.read", "sales.order.operate", "sales.config"}
    session = SimpleNamespace(info={})  # one unit of work's session
    a = _actor()
    for key in ("sales.order.operate", "sales.order.operate", "sales.config", "sales.read"):
        assert await deps.check_permission(session, a, key)
    assert sorted(identity.calls) == ["sales.config", "sales.order.operate", "sales.read"]  # sales.read once, not 3×
    other = SimpleNamespace(info={})  # another unit asks afresh
    assert await deps.check_permission(other, a, "sales.read") and identity.calls.count("sales.read") == 2
