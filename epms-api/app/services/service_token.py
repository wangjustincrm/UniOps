"""Short-lived service token for epms-api -> file-api calls (ISS-0312).

file-api only lets a module back end read or delete a stored file; a user's
access token is refused there. epms-api checks the user's permission first
(that is the real guard), then fetches / deletes with this token.
"""
from datetime import datetime, timezone

from jose import jwt

from app.core.config import settings

SERVICE_NAME = "epms"
SERVICE_TOKEN_TTL_SECONDS = 300


def mint_service_token() -> str:
    now = int(datetime.now(timezone.utc).timestamp())
    payload = {
        "sub": f"service:{SERVICE_NAME}",
        "type": "service",
        "service": SERVICE_NAME,
        "iat": now,
        "exp": now + SERVICE_TOKEN_TTL_SECONDS,
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
