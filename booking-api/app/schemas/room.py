"""Pydantic schemas for MeetingRoom CRUD endpoints."""
import uuid
from datetime import datetime, time

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.schemas.booking import BookingSlimOut  # noqa: F401 — re-exported for Task 6

# Name and code are required (BK-ROOM-02): blank or spaces-only is refused,
# and surrounding spaces are not stored (ISS-0420).
RequiredText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class RoomBase(BaseModel):
    name: str
    code: str
    campus: str | None = None
    building: str | None = None
    floor: str | None = None
    area: str | None = None
    capacity: int = Field(gt=0)
    equipment: list[str] = []
    room_type: str = "standard"
    open_time_start: time | None = None
    open_time_end: time | None = None
    advance_booking_days: int | None = None
    owner_department: str | None = None
    notes: str | None = None
    image_file_ids: list[uuid.UUID] = []


class RoomCreate(RoomBase):
    # Input only: RoomOut keeps plain str so a room saved blank before this
    # rule can still be listed and fixed.
    name: RequiredText
    code: RequiredText


class RoomUpdate(BaseModel):
    """All fields optional — only provided fields are applied."""
    name: RequiredText | None = None
    code: RequiredText | None = None
    campus: str | None = None
    building: str | None = None
    floor: str | None = None
    area: str | None = None
    capacity: int | None = Field(default=None, gt=0)
    equipment: list[str] | None = None
    room_type: str | None = None
    open_time_start: time | None = None
    open_time_end: time | None = None
    advance_booking_days: int | None = None
    owner_department: str | None = None
    notes: str | None = None
    image_file_ids: list[uuid.UUID] | None = None

    @field_validator("name", "code")
    @classmethod
    def _not_null(cls, v: str | None) -> str:
        # Leaving the field out keeps the saved value; sending null would
        # blank a required field.
        if v is None:
            raise ValueError("must not be empty")
        return v


class RoomOut(RoomBase):
    id: uuid.UUID
    status: str
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True)


class StatusChangeIn(BaseModel):
    status: str = Field(pattern="^(available|disabled|maintenance)$")
    notes: str | None = None


class StatusChangeOut(BaseModel):
    room: RoomOut
    affected_future_bookings: int


class RoomWithStatusOut(RoomOut):
    status_now: str
    next_meeting_at: datetime | None = None


class RoomDetailOut(RoomWithStatusOut):
    # Opening hours that apply, "HH:MM": the room's own, or the configured
    # default when it has none (BK-ROOM-04, ISS-0395).
    hours_start: str
    hours_end: str
    today_bookings: list[BookingSlimOut]
    week_bookings: list[BookingSlimOut]
