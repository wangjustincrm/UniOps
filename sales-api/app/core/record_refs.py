"""Sales' columns that name a record of any type, and what their stored values mean (design F0.4, platform/record_refs.py).

The stored values stay as they are (no migration): a file's link says 'order' / 'transfer'; the audit trail and the
outbox say the table's name. tests/test_record_refs_stored.py holds every such column declared here and every value the
code writes mapped.
"""
from __future__ import annotations

from app.platform.record_refs import ALIAS, RECORD_REFS, TABLE, StoredRef

DOCUMENT_LINKS = RECORD_REFS.register("sales_document_links.entity_type", StoredRef(
    "sales_document_links", "entity_type", ALIAS, aliases={"order": "sales.order", "transfer": "sales.transfer"}))
AUDIT = RECORD_REFS.register("sales_audit.entity", StoredRef("sales_audit", "entity", TABLE))
OUTBOX = RECORD_REFS.register("sales_outbox.entity_type", StoredRef("sales_outbox", "entity_type", TABLE))
