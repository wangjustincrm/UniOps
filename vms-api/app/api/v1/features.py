"""GET /api/v1/features — which switchable features are open for the caller.

Read by the VMS frontend so the menu, routes and links match what the server
allows (VMS Admin → Invitations, app.services.invitations):

  - invitations:          the caller may create and manage invitations
                          ("Invite Visitors", "Invitations", links to them);
  - invitation_check_in:  the links of invitation visits work (the visitor's
                          QR code page and /check-in): every mode but 'off'.
"""
from fastapi import APIRouter
from pydantic import BaseModel

from app.core.deps import CurrentUserPayload, SessionDep
from app.services import invitations as invitations_svc

router = APIRouter(prefix="/features", tags=["features"])


class Features(BaseModel):
    invitations: bool
    invitation_check_in: bool


@router.get("", response_model=Features)
async def get_features(db: SessionDep, user: CurrentUserPayload):
    return Features(
        invitations=await invitations_svc.feature_for(db, user.get("sub")),
        invitation_check_in=await invitations_svc.feature_public_open(db),
    )
