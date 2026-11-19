from fastapi import APIRouter

from app.api.v1 import cycles, health, oversight, performance

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(cycles.router)
api_router.include_router(oversight.router)
api_router.include_router(performance.router)
