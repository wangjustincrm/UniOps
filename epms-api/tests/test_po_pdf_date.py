"""The PO PDF's "PO Date" is the PO's own date, never the generation date (ISS-0236).

It used to print the day the PDF was generated, so it moved every time the PDF
was produced again (after the last sign-off signature, or Regenerate PDF):
PO-400-2610-13, created and approved 29/10, printed 2026-NOV-06 after a
regenerate on 06/11. Cassie decided 2026-12-04: the approval date for a PO
raised in EPMS; for an NC-mirrored PO its creation time (taken from NC by the
sync); failing both, the creation date. The generation time stays in the footer.

Same approach as test_po_pdf_footer.py: ORM rows in memory, the renderer called
synchronously, the shown text read back from the PDF.
"""
import re
from datetime import datetime, timezone

from app.core.plant_time import fmt_date
from app.services import pdf_po
from app.services.pdf_po import generate_po_pdf, po_pdf_date
from tests.test_po_pdf_footer import _po
from tests.test_pr_pdf_budget_account import _shown_text

_NOW = datetime(2026, 11, 6, 19, 30, tzinfo=timezone.utc)        # day the PDF is generated
_CREATED = datetime(2026, 10, 29, 21, 3, tzinfo=timezone.utc)    # 17:03 in Toronto, 29 Oct
_APPROVED = datetime(2026, 10, 30, 14, 0, tzinfo=timezone.utc)


def _po_date_shown(monkeypatch, po_date=None, **kw) -> str:
    monkeypatch.setattr(pdf_po, "plant_now", lambda: _NOW)
    shown = _shown_text(generate_po_pdf(_po(created_at=_CREATED, **kw), "Canada Royal Milk",
                                        None, None, None, None, None, po_date))
    m = re.search(r"PO Date (\d{4}-[A-Z]{3}-\d{2})", shown)
    assert m, shown[:400]
    return m.group(1)


def test_po_date_is_the_given_approval_date(monkeypatch):
    assert _po_date_shown(monkeypatch, po_date=_APPROVED) == fmt_date(_APPROVED)


def test_po_date_falls_back_to_creation_not_today(monkeypatch):
    shown = _po_date_shown(monkeypatch)
    assert shown == fmt_date(_CREATED) == "2026-OCT-29"
    assert shown != fmt_date(_NOW)


def test_regenerating_later_keeps_the_po_date(monkeypatch):
    first = _po_date_shown(monkeypatch, po_date=_APPROVED)
    monkeypatch.setattr(pdf_po, "plant_now", lambda: datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc))
    again = _shown_text(generate_po_pdf(_po(created_at=_CREATED), "Canada Royal Milk",
                                        None, None, None, None, None, _APPROVED))
    assert f"PO Date {first}" in again


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class _Db:
    """Answers the one max(approve event) query po_pdf_date makes."""
    def __init__(self, value):
        self.value, self.calls = value, 0

    async def execute(self, _stmt):
        self.calls += 1
        return _Result(self.value)


async def test_epms_po_uses_its_last_approval():
    db = _Db(_APPROVED)
    assert await po_pdf_date(db, _po()) == _APPROVED
    assert db.calls == 1


async def test_nc_po_uses_its_creation_time():
    db = _Db(_APPROVED)
    assert await po_pdf_date(db, _po(source="nc")) is None   # -> created_at (NC's creationtime)
    assert db.calls == 0


async def test_unapproved_po_has_no_approval_date():
    assert await po_pdf_date(_Db(None), _po()) is None
