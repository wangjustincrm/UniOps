"""Who is asking (the access token, passed on to every service) and the session of the
assistant's own two tables."""
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_token
from app.db.session import get_session

bearer_scheme = HTTPBearer()
SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def get_current_user_payload(
        credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer_scheme)]) -> dict:
    refused = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Could not validate credentials",
                            headers={"WWW-Authenticate": "Bearer"})
    try:
        payload = decode_token(credentials.credentials)
    except JWTError:
        raise refused
    if payload.get("type") != "access":
        raise refused
    return payload


CurrentUserPayload = Annotated[dict, Depends(get_current_user_payload)]


async def get_bearer_token(
        credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer_scheme)]) -> str:
    return credentials.credentials


BearerToken = Annotated[str, Depends(get_bearer_token)]
