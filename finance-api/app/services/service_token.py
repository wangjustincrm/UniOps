"""Short-lived service token for this service's calls to file-api (ISS-0312).

file-api no longer accepts a user's own sign-in token for download / delete.
The endpoint here checks the user's right to the document first (that check is
the real guard), then calls file-api as this service with the token below.
Uploads still forward the user's own token.

Payload (fixed design, same in every module back end):
  {"sub": "service:<name>", "type": "service", "service": "<name>",
   "iat": <now>, "exp": <now + 300 s>}
Signed with this service's existing JWT secret and algorithm.
"""
import time

from jose import jwt

from app.core.config import settings

SERVICE_NAME = "finance"
TOKEN_TTL_SECONDS = 300


def mint_service_token() -> str:
    now = int(time.time())
    payload = {
        "sub": f"service:{SERVICE_NAME}",
        "type": "service",
        "service": SERVICE_NAME,
        "iat": now,
        "exp": now + TOKEN_TTL_SECONDS,
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
