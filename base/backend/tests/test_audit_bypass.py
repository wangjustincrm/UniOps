"""Record more, never less (user 2026-11-23): a Core UPDATE / DELETE skips the audit trail (it sees ORM objects only).
Every such statement in uniops_base/ is listed here with why it may skip it; a new one fails until it is audited (the ORM, or
uniops_base.audit.audit_also) or listed with its reason."""
import pathlib
import re

APP = pathlib.Path(__file__).resolve().parents[1] / "uniops_base"
CORE_WRITE = re.compile(r"execute\(\s*(?:sa\.)?(update|delete)\(\s*([A-Za-z_][\w.]*)")

ALLOWED = {
    ("views.py", "update", "m"): "a person's other saved views lose the default flag: a preference, not a record",
    ("jobs.py", "update", "m"): "the job runner's lease / heartbeat on the runs table: bookkeeping every tick",
    ("tree.py", "update", "model"): "a moved subtree's path and depth: derived bookkeeping; the moved node's "
                                     "parent_id goes through the ORM and is audited (tests/test_tree.py)",
    ("tree.py", "update", "t"): "rebuild_paths: path and depth written again from parent_id (derived bookkeeping)",
    ("identity/provider/admin.py", "update", "ProviderLock"): "Unlock ends the lockout's bookkeeping rows (set by the "
                                                                "limit, never audited); the audited fact is the "
                                                                "ProviderUnlock row it adds (tests/test_unlock.py)",
    ("identity/provider/admin.py", "delete", "ProviderFailure"): "Unlock forgets the person's counted failures "
                                                                   "(bookkeeping, as the sign-in removes them)",
    ("identity/provider/admin.py", "update", "ProviderPasswordLink"): "a new password link ends the person's earlier "
                                                                        "live ones (replaced); the audited fact is the "
                                                                        "new link's row, with its reason "
                                                                        "(tests/test_password_link.py)",
    ("connections/scheduler.py", "update", "t"): "a run's outcome written on its connection (last run, next run): "
                                                 "the scheduler's bookkeeping, the run row is the record "
                                                 "(tests/test_connections.py)",
    ("notifications/engine.py", "update", "r"): "how a queued mail ended (status, tries, when): the history row is itself "
                                                "the record of the message; nobody edits it (tests/test_notifications.py)",
}


def _sites():
    for f in APP.rglob("*.py"):
        for m in CORE_WRITE.finditer(f.read_text(encoding="utf-8")):
            yield (f.relative_to(APP).as_posix(), m.group(1), m.group(2))


def test_every_core_update_or_delete_is_audited_or_listed_with_why():
    found = set(_sites())
    assert found - set(ALLOWED) == set(), "audit these (ORM or audit_also), or list them with why"
    assert set(ALLOWED) - found == set(), "listed but gone: take them out of ALLOWED"


def test_the_guard_sees_a_core_write():
    assert CORE_WRITE.search("await s.execute(update(Order).where(Order.id == 1))")
    assert CORE_WRITE.search("await s.execute(sa.delete(StockMove).where(x))")


SECRETISH = re.compile(r"password|secret|token", re.I)


