"""The Assistant's endpoints, at the paths epms-api has them."""
from fastapi import APIRouter, Depends

from app.api.v1.assistant_chat import router as chat_router
from app.api.v1.assistant_query import router as query_router
from app.api.v1.assistant_saved import router as saved_router
from app.core.deps import BearerToken, CurrentUserPayload
from app.services import assistant_port


async def definitions(user: CurrentUserPayload, token: BearerToken) -> None:
    """What the services define, before a question is read with it."""
    await assistant_port.refresh(assistant_port.HttpPort(None, None, user, token))


api_router = APIRouter()
api_router.include_router(query_router, dependencies=[Depends(definitions)])
api_router.include_router(chat_router, dependencies=[Depends(definitions)])
api_router.include_router(saved_router)
