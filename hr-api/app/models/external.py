"""Read-only views of tables owned by other services (same physical database).

They sit on their own declarative base, so nothing here is ever created, dropped
or migrated by hr-api: Base.metadata holds only hr_* tables. Only the columns
hr-api reads are declared. The one write is to `tasks` (owned by epms-api),
which every module writes for the Task Inbox.
"""
import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class ExternalBase(DeclarativeBase):
    pass


class Employee(ExternalBase):           # mdm-api (Staff)
    __tablename__ = "employees"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    employee_number: Mapped[str] = mapped_column(String(6))
    source: Mapped[str] = mapped_column(String(10))           # adp | non_adp
    display_name: Mapped[str] = mapped_column(String(255))
    job_title: Mapped[str | None] = mapped_column(String(255))
    department_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String(10))
    hire_date: Mapped[date | None] = mapped_column(Date)
    pay_type: Mapped[str | None] = mapped_column(String(10))
    is_manager: Mapped[bool] = mapped_column(Boolean)


class OrgNode(ExternalBase):            # mdm-api (Org Chart reporting lines)
    __tablename__ = "org_nodes"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str | None] = mapped_column(String(255))
    title: Mapped[str | None] = mapped_column(String(255))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class OrgUnit(ExternalBase):            # mdm-api (Org Chart departments)
    __tablename__ = "org_units"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    department_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    head_employee_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class Department(ExternalBase):         # mdm-api
    __tablename__ = "departments"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(255))


class User(ExternalBase):               # epms-api / identity
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    email: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean)
    erp_person_code: Mapped[str | None] = mapped_column(String(50))


class Task(ExternalBase):               # epms-api (Task Inbox)
    __tablename__ = "tasks"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    type: Mapped[str] = mapped_column(String(40))
    priority: Mapped[str] = mapped_column(String(10), default="normal")
    document_type: Mapped[str] = mapped_column(String(10))
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    document_number: Mapped[str] = mapped_column(String(40))
    assigned_role: Mapped[str] = mapped_column(String(50))
    assigned_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    due_date: Mapped[date | None] = mapped_column(Date)
    # Template variables for the e-mail; epms's notifier reads, never writes them.
    # hr-api also keeps the review round here ({"hr_round": n}).
    notify_vars: Mapped[dict | None] = mapped_column(JSONB)
    # NULL = epms's notifier sends (again): how a reminder re-sends a task e-mail.
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_completed: Mapped[bool] = mapped_column(Boolean, default=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
