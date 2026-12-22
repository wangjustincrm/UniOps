"""Text that starts with "=" stays text in our .xlsx exports (ISS-0420 A14).

openpyxl stores any string that begins with "=" as a FORMULA. A supplier or
item description such as "=ACME" then turns into a formula Excel either
evaluates or, when it does not parse, drops with "Removed Records: Formula".
None of the EPMS exports writes a real formula, so every such cell is marked
as plain text just before saving: what the cell shows does not change.
Same rule as Finance FIN-BA-07 (finance-api app/services/xlsx_text.py);
for EPMS it is Cassie's decision of 2026-12-15, not a PRD rule.

Pure openpyxl, no app imports: the export builders stay unit-testable.
"""
from __future__ import annotations

from openpyxl.workbook.workbook import Workbook


def keep_text(wb: Workbook) -> None:
    """Mark every string cell starting with "=" in `wb` as text."""
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    cell.data_type = "s"
