"""Every field a list's rows carry (a column a page can show) can be sorted or filtered by — or says why not (the user,
2026-12-01: the Invoices PO had no header tools, unnoticed). A field without either shows a bare header: it is a
system field (an id, a version, who changed it), declared `display_only` on its repository with a reason, or still
waiting for the user's decision (PENDING below). A new field of the rows fails here until one of those is true."""
import pytest

from tests.test_list_resources import LISTS

# Waiting for the user (2026-12-01): shown on their page by default with no sort or search. Not display_only: whether
# they should sort and filter is the user's call. (Items' Units is a list of units, not a field /meta offers.)
PENDING = {
    ("TransferService", "from_warehouse"): "Transfers: From",
    ("TransferService", "to_warehouse"): "Transfers: To",
    ("NotificationService", "delivery"): "Notification history: Delivery",
}


def system(name: str) -> bool:
    """An id, a version, a key to another record, who changed it: never sorted or filtered by in a list."""
    return name in ("id", "version") or name.endswith("_id") or name.endswith("_by_name")


def bare(svc) -> list[str]:
    return [f["name"] for f in svc.repo_cls.field_meta(svc.read_schema) if f["in_row"] and not f["filterable"] and not f["sortable"]]


@pytest.mark.parametrize("svc", LISTS, ids=[c.__name__ for c in LISTS])
def test_every_shown_field_sorts_or_filters_or_says_why_not(svc):
    repo = svc.repo_cls
    unexplained = [n for n in bare(svc) if not system(n) and n not in repo.display_only and (svc.__name__, n) not in PENDING]
    assert not unexplained, f"{svc.__name__}: {unexplained} sort and filter by nothing: make them sortable / filterable, or declare " \
                            f"{repo.__name__}.display_only = {{field: reason}}"


@pytest.mark.parametrize("svc", LISTS, ids=[c.__name__ for c in LISTS])
def test_display_only_is_true_and_has_a_reason(svc):
    """A declaration never outlives its field: it names a field the rows carry that still sorts and filters by nothing."""
    repo = svc.repo_cls
    stale = sorted(set(repo.display_only) - set(bare(svc)))
    assert not stale, f"{repo.__name__}.display_only names {stale}: not a bare field of its rows (gone, or now sortable / filterable)"
    assert all(len(r.strip()) >= 8 for r in repo.display_only.values()), f"{repo.__name__}: every display_only field says why"


def test_pending_are_still_pending():
    by_name = {c.__name__: c for c in LISTS}
    for (svc, field), what in PENDING.items():
        assert field in bare(by_name[svc]), f"{what} ({svc}.{field}) is no longer bare: take it out of PENDING"
        assert field not in by_name[svc].repo_cls.display_only, f"{what}: pending the user, not display_only"


def test_the_guard_catches_a_bare_field(monkeypatch):
    """The Invoices PO as it was: in the rows, neither sortable nor filterable, not declared — flagged."""
    from app.services.invoice_views import InvoiceRepository, InvoiceService
    monkeypatch.setattr(InvoiceRepository, "sortable", {k: v for k, v in InvoiceRepository.sortable.items() if k != "po"})
    monkeypatch.setattr(InvoiceRepository, "filterable", {k: v for k, v in InvoiceRepository.filterable.items() if k != "po"})
    with pytest.raises(AssertionError, match="'po'"):
        test_every_shown_field_sorts_or_filters_or_says_why_not(InvoiceService)
