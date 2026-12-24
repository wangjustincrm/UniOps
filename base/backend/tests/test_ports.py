"""Dependency inversion (DIP review 2026-12-24): a module of the base depends on another's public port, never on its
private names. Each private name still reached across modules is listed in KNOWN with the finding that removes it;
a new reach fails, and a fixed one must leave the list (it can only shrink)."""
import ast
import logging
from pathlib import Path

from uniops_base import security
from uniops_base.identity import sign_in

BASE = Path(__file__).resolve().parents[1] / "uniops_base"

KNOWN = {
    # D2: the provider pages' helpers belong in provider/pages.py
    *{(f"identity.provider.{m}", "identity.provider.endpoints", n) for m, ns in {
        "change": ("_page", "_set"), "links": ("_FIND_PERSON", "_page", "_set", "_single"),
        "logout": ("_FORM", "_page", "_set", "_single"), "password": ("_page", "_set"),
        "second_step": ("_FORM", "_login_page", "_page", "_set", "_single")}.items() for n in ns},
    # D3: the R3 gate belongs in identity/access.py
    ("identity.org_units", "identity.services", "_not_held"),
    ("identity.role_access", "identity.services", "_not_held"),
    ("identity.role_access", "identity.services", "_live_role_keys"),
    ("identity.starting_set", "identity.services", "_not_held"),
    ("identity.starting_set", "identity.services", "_live_role_keys"),
    # D4: tasks and notifications need a directory port, not identity's data rules
    ("notifications.service", "identity.data_rules", "_Words"),
    ("notifications.steps", "identity.data_rules", "_day_start"),
    # D6: small private reaches
    ("field_access", "data_filter", "_sync"),
    ("human_errors", "repository", "_humanise"),
    ("services", "repository", "_humanise"),
    ("table_settings", "repository", "_humanise"),
    ("identity.data_rules", "data_rules", "_literal"),
    ("identity.data_rules", "data_rules", "_operand"),
    ("identity.data_rules", "identity.field_access", "_mine"),
    ("identity.role_access", "identity.field_access", "_mine"),
    ("identity.role_access", "identity.data_rules", "_block_out"),
    ("identity.provider.admin", "identity.sign_in_admin", "_reason"),
    # D7: upgrade.py edits the key sources' SQL as text
    ("identity.upgrade", "identity.access", "_KEY_SOURCES"),
}


def private_reaches(base: Path = BASE) -> tuple[set[tuple[str, str, str]], int]:
    """(importer, source, name) for each private name imported from another base module, dotted names without the
    `uniops_base.` prefix; and how many files were read."""
    found, files = set(), 0
    for p in sorted(base.rglob("*.py")):
        files += 1
        parts = list(p.relative_to(base.parent).with_suffix("").parts)
        package = parts[:-1]  # a module's package; for __init__.py, its own
        mod = ".".join(parts)
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ImportFrom):
                continue
            if node.level:
                anchor = package[: len(package) - node.level + 1]
                src = ".".join(anchor + ([node.module] if node.module else []))
            else:
                src = node.module or ""
            if not src.startswith("uniops_base") or src == mod:
                continue
            for a in node.names:
                if a.name.startswith("_") and not a.name.startswith("__"):
                    found.add((mod.removeprefix("uniops_base."), src.removeprefix("uniops_base."), a.name))
    return found, files


def test_no_module_reaches_a_new_private_name_of_another():
    found, files = private_reaches()
    assert files >= 40, "the walk found too few base modules — is the path right?"
    assert found, "no private reach at all: the walk is broken (KNOWN is not empty yet)"
    assert found - KNOWN == set()


def test_a_fixed_reach_leaves_the_known_list():
    found, _ = private_reaches()
    assert KNOWN - found == set()


def test_the_walk_finds_a_planted_reach_absolute_or_relative_and_not_a_public_or_own_name(tmp_path):
    """The positive half: the rule is not passing on a walk that sees nothing."""
    pkg = tmp_path / "uniops_base"
    (pkg / "sub").mkdir(parents=True)
    for f, src in {"__init__.py": "", "b.py": "_x = 1\nx = 2\n", "sub/__init__.py": "from ._y import z\n",
                   "sub/_y.py": "z = 1\n", "sub/c.py": "from ..b import _x\nfrom uniops_base.b import x\n",
                   "a.py": "from uniops_base.sub.c import _q\nfrom uniops_base.a import _own\n"}.items():
        (pkg / f).write_text(src)
    found, files = private_reaches(pkg)
    assert files == 6
    assert found == {("sub.c", "b", "_x"), ("a", "sub.c", "_q")}


def test_the_old_private_name_is_the_port_itself_for_one_release():
    assert sign_in._event is security.emit


async def test_a_security_event_goes_to_the_log_line_and_the_installed_sink(caplog):
    saved: list[tuple[security.SecurityEvent, str]] = []

    async def sink(event: security.SecurityEvent, level: str) -> None:
        saved.append((event, level))

    before = security.current_sink()
    security.use_sink(sink)
    try:
        with caplog.at_level(logging.WARNING, logger="uniops_base.identity.security"):
            await security.emit("sessions_revoked", user_id=7, user_name="Ivy", ip="10.0.0.1", reason="test", sessions=2)
            await security.emit("login_succeeded", user_id=None)
    finally:
        security.use_sink(before)
    (e, level), (ok, ok_level) = saved
    assert (e.action, e.user_id, e.user_name, e.client_ip, e.detail) == (
        "sessions_revoked", "7", "Ivy", "10.0.0.1", {"reason": "test", "sessions": 2})
    assert level == "WARNING" and (ok.user_id, ok_level) == (None, "INFO")
    assert [r.name for r in caplog.records].count("uniops_base.identity.security") == 2
