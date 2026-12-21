from typing import Annotated
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from app.core.config import settings

bearer_scheme = HTTPBearer()


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer_scheme)],
) -> dict:
    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    if payload.get("type") != "access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token type")
    return payload


CurrentUser = Annotated[dict, Depends(get_current_user)]


# ── Service tokens (ISS-0312) ────────────────────────────────────────────────
# Module back ends mint a short-lived token when they call file-api:
#   {"sub": "service:<name>", "type": "service", "service": "<name>", "iat", "exp"}
# signed with the same JWT secret / algorithm. Only these may read or delete
# stored files; the module's own permission check is the real guard, so a
# user's access token can no longer fetch any file by id directly.
SERVICE_NAMES = frozenset({"epms", "oa", "vms", "finance", "booking"})

# uploaded_by is NOT NULL (no FK); a service-token upload has no user.
SERVICE_UPLOADER_ID = "00000000-0000-0000-0000-000000000000"


def _decode(token: str) -> dict:
    try:
        return jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    except JWTError:  # bad signature, malformed, expired
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")


def _check_service_token(payload: dict) -> dict:
    service = payload.get("service")
    if (
        service not in SERVICE_NAMES
        or payload.get("sub") != f"service:{service}"
        or "exp" not in payload  # never accept a service token without expiry
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    return payload


async def get_service_caller(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer_scheme)],
) -> dict:
    """Download / meta / delete: a valid service token only.

    User access token -> 403; refresh / MFA / unknown type -> 401.
    """
    payload = _decode(credentials.credentials)
    token_type = payload.get("type")
    if token_type == "service":
        return _check_service_token(payload)
    if token_type == "access":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Service token required")
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token type")


async def get_uploader(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer_scheme)],
) -> dict:
    """Upload: a user access token (as before) or a valid service token."""
    payload = _decode(credentials.credentials)
    token_type = payload.get("type")
    if token_type == "access":
        return payload
    if token_type == "service":
        return _check_service_token(payload)
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token type")


ServiceCaller = Annotated[dict, Depends(get_service_caller)]
Uploader = Annotated[dict, Depends(get_uploader)]
