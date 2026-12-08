"""L8.1 HTTP (CORE_DESIGN §4.8). Stage 1, PR 1: the operational health route only."""

from .health import HEALTH_PATH, health_router

__all__ = ["HEALTH_PATH", "health_router"]
