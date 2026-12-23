"""A connection's columns, for the application's own declarative base (docs/design/connections.md §3):

    class Connection(Record, ConnectionMixin, SftpFields, Base, record_type="app.connection", label="Connection",
                     read=CONNECTIONS_READ, write=CONNECTIONS_MANAGE, title="name"):
        __tablename__ = "<prefix>_connections"

`ConnectionMixin` is what every kind has; `SftpFields` the SFTP kind's (the folder names are the first module's, which
`uniops_base/sftp.py` reads by attribute). The secret is a NAME only (`secret_name`): its value lives in the server
environment and is read there at call time. The `last_run_*` / `next_run_at` columns are the scheduler's: written with
a Core UPDATE, never audited, never a new version."""
from __future__ import annotations

from datetime import datetime, time

from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, String, Text, Time, false, true
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from uniops_base.entities import Audited, Deactivatable, Versioned

LEAVE, MOVE = "leave", "move"
AFTER_READ = (LEAVE, MOVE)
MIN_MINUTES, MAX_MINUTES = 1, 1440
DEFAULT_MINUTES = 15
NAME_MAX, SECRET_NAME_MAX = 80, 120


class ConnectionMixin(Audited, Versioned, Deactivatable):
    # a password typed into Secret name by mistake (refused) must not stay in the audit log's parameters
    __hidden_parameters__ = ("secret_name",)

    name: Mapped[str] = mapped_column(String(NAME_MAX), nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    username: Mapped[str | None] = mapped_column(String(120), nullable=True)
    secret_name: Mapped[str | None] = mapped_column(String(SECRET_NAME_MAX), nullable=True)  # a NAME, never a value
    schedule_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=DEFAULT_MINUTES,
                                                  server_default=str(DEFAULT_MINUTES))
    # a new connection runs only once someone turns it on
    schedule_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    active_from: Mapped[time | None] = mapped_column(Time, nullable=True)
    active_to: Mapped[time | None] = mapped_column(Time, nullable=True)
    active_days: Mapped[str | None] = mapped_column(String(40), nullable=True)  # "Mon,Tue"; empty: every day
    # the login latch: a refused login stops every login (runs and Test) until a manager clears it
    auth_failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    auth_failed_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # the scheduler's own
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_status: Mapped[str | None] = mapped_column(String(10), nullable=True)
    last_run_summary: Mapped[str | None] = mapped_column(String(300), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @declared_attr.directive
    def __table_args__(cls) -> tuple:  # noqa: N805
        t = cls.__tablename__
        return (
            CheckConstraint(f"schedule_minutes BETWEEN {MIN_MINUTES} AND {MAX_MINUTES}", name=f"ck_{t}_minutes"),
            CheckConstraint("(active_from IS NULL) = (active_to IS NULL)", name=f"ck_{t}_window"),
            CheckConstraint("port IS NULL OR port BETWEEN 1 AND 65535", name=f"ck_{t}_port"),
        )


class SftpFields:
    host_key: Mapped[str | None] = mapped_column(Text, nullable=True)  # the pinned key, "type base64"
    can_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    can_write: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    inbound_folder: Mapped[str | None] = mapped_column(String(255), nullable=True)    # the read folder
    outbound_folder: Mapped[str | None] = mapped_column(String(255), nullable=True)   # the write folder
    processed_folder: Mapped[str | None] = mapped_column(String(255), nullable=True)  # the archive (after read: move)
    error_folder: Mapped[str | None] = mapped_column(String(255), nullable=True)
    after_read: Mapped[str] = mapped_column(String(10), nullable=False, default=LEAVE, server_default=LEAVE)
    stable_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


__all__ = ["AFTER_READ", "DEFAULT_MINUTES", "LEAVE", "MAX_MINUTES", "MIN_MINUTES", "MOVE", "NAME_MAX",
           "SECRET_NAME_MAX", "ConnectionMixin", "SftpFields"]
