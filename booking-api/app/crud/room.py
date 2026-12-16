"""CRUD operations for MeetingRoom."""
from __future__ import annotations

import uuid
from datetime import datetime, time, timezone

from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.room import MeetingRoom
from app.models.booking import Booking
from app.schemas.room import RoomCreate, RoomUpdate


def opening_hours_error(start: time | None, end: time | None) -> str | None:
    """Message when a room's own opening hours cannot work (ISS-0407); None if fine.
    A blank side follows the module default (BK-ROOM-04)."""
    if start is not None and end is not None and start >= end:
        return "Open Time Start must be earlier than Open Time End."
    return None


async def create_room(db: AsyncSession, data: RoomCreate) -> MeetingRoom:
    """Create a new room. Raises IntegrityError on duplicate code."""
    kwargs = data.model_dump()
    # JSONB columns require plain strings, not UUID objects.
    if kwargs.get("image_file_ids") is not None:
        kwargs["image_file_ids"] = [str(i) for i in kwargs["image_file_ids"]]
    room = MeetingRoom(**kwargs)
    db.add(room)
    await db.flush()  # raises IntegrityError on unique violation before commit
    await db.refresh(room)
    return room


async def get_room(db: AsyncSession, room_id: uuid.UUID) -> MeetingRoom | None:
    result = await db.execute(select(MeetingRoom).where(MeetingRoom.id == room_id))
    return result.scalar_one_or_none()


async def list_rooms(
    db: AsyncSession,
    *,
    floor: str | None = None,
    area: str | None = None,
    status: str | None = None,
) -> list[MeetingRoom]:
    q = select(MeetingRoom)
    if floor is not None:
        q = q.where(MeetingRoom.floor == floor)
    if area is not None:
        q = q.where(MeetingRoom.area == area)
    if status is not None:
        q = q.where(MeetingRoom.status == status)
    result = await db.execute(q.order_by(MeetingRoom.name))
    return list(result.scalars().all())


async def update_room(
    db: AsyncSession, room: MeetingRoom, data: RoomUpdate
) -> MeetingRoom:
    """Apply only the provided fields (excludes unset)."""
    for field, value in data.model_dump(exclude_unset=True).items():
        # JSONB columns require plain strings, not UUID objects.
        if field == "image_file_ids":
            # Coerce None to [] to respect NOT NULL constraint.
            if value is None:
                value = []
            else:
                value = [str(i) for i in value]
        setattr(room, field, value)
    await db.flush()
    await db.refresh(room)
    return room


async def change_room_status(
    db: AsyncSession, room: MeetingRoom, status: str, notes: str | None
) -> tuple[MeetingRoom, int]:
    """Update room status and count affected future confirmed bookings."""
    room.status = status
    if notes is not None:
        # The box opens with the room's current note, so empty = cleared (ISS-0407).
        room.notes = notes or None
    await db.flush()

    now = datetime.now(timezone.utc)
    count_q = (
        select(func.count())
        .select_from(Booking)
        .where(
            Booking.room_id == room.id,
            Booking.status == "confirmed",
            Booking.starts_at > now,
        )
    )
    affected = (await db.execute(count_q)).scalar_one()
    await db.refresh(room)
    return room, affected
