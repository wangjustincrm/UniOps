"""Sales' record types checked when the app starts (design F0.4): the declarations a request relies on — every
permission a record type names is Sales', every parent is reached through a foreign key to its key, every part agrees
with its parent, no chain is too long, no table is two record types — are checked once, before the first request; a
problem stops the start instead of answering a 500 (or a wrong 404) later."""
from __future__ import annotations

import app.models  # noqa: F401 — every class line has run
from app.core.permissions import SALES_PERMISSIONS
from app.platform.record_refs import tables_of
from app.platform.records import finalize_record_types, record_types_of, validate_record_types


def check_record_types() -> None:
    finalize_record_types()
    types = record_types_of()
    problems = validate_record_types(types, SALES_PERMISSIONS)
    try:
        tables_of(types)
    except ValueError as e:
        problems.append(str(e))
    if problems:
        raise RuntimeError("Sales record types: " + "; ".join(problems))
