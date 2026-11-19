"""Current user and DB session."""
import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_token
from app.db.session import get_session

bearer_scheme = HTTPBearer()


async def get_current_user_payload(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer_scheme)],
) -> dict:
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Could not validate credentials",
                                 headers={"WWW-Authenticate": "Bearer"})
    try:
        payload = decode_token(credentials.credentials)
    except JWTError:
        raise unauthorized
    if payload.get("type") != "access" or not payload.get("sub"):
        raise unauthorized
    try:
        uuid.UUID(payload["sub"])
    except ValueError:
        raise unauthorized
    return payload


Payload = Annotated[dict, Depends(get_current_user_payload)]
Db = Annotated[AsyncSession, Depends(get_session)]
