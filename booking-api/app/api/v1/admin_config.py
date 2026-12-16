"""Admin endpoints for BookingConfig (module-level settings)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status

from app.core.deps import SessionDep
from app.core.permissions import AdminUser
from app.crud.config import get_or_create_config, rules_errors
from app.schemas.config import ConfigOut, ConfigUpdate

router = APIRouter()


@router.get("", response_model=ConfigOut)
async def get_config(db: SessionDep, _: AdminUser) -> Any:
    config = await get_or_create_config(db)
    return config


@router.put("", response_model=ConfigOut)
async def update_config(
    data: ConfigUpdate,
    db: SessionDep,
    _: AdminUser,
) -> Any:
    config = await get_or_create_config(db)
    if data.smtp_settings is not None:
        config.smtp_settings = data.smtp_settings
    if data.rules is not None:
        merged = {**config.rules, **data.rules}
        # ISS-0419: an empty / negative value or Min > Max made every booking fail.
        errors = rules_errors(merged)
        if errors:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail=" ".join(errors))
        config.rules = merged
    if data.organizer_mode is not None:
        config.organizer_mode = data.organizer_mode
    await db.flush()
    await db.refresh(config)
    return config
