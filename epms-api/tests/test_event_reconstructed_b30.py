"""ISS-0273: approval events rebuilt by the PMS history import are flagged, so
the PO timeline does not show their reconstructed actor as the PO's creator."""
import uuid
from datetime import datetime, timezone

from app.schemas.pr import ApprovalEventResponse


def _event(comment):
    return ApprovalEventResponse(
        id=uuid.uuid4(), document_type="po", document_id=uuid.uuid4(), document_number="PO-1",
        step_idx=0, action="submit", actor_id=uuid.uuid4(), actor_role="requester",
        comment=comment, created_at=datetime.now(timezone.utc))


def test_reconstructed_events_are_flagged():
    assert _event("[reconstructed]").reconstructed is True
    assert _event("[reconstructed] approved in PMS").reconstructed is True
    assert _event("[reconstructed]").model_dump()["reconstructed"] is True


def test_other_events_are_not():
    assert _event(None).reconstructed is False
    assert _event("Looks fine").reconstructed is False
    assert _event("note mentions [reconstructed] later").reconstructed is False
    # The kind is unchanged by the flag.
    assert _event("[reconstructed]").kind == "manual"
