from __future__ import annotations

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from uniops_base.entities import Audited, Deactivatable, Versioned
from uniops_base.records import Record

from demo_app.db import DemoBase


class Contact(Record, Audited, Versioned, Deactivatable, DemoBase, record_type="contacts.contact", label="Contact",
              read="contacts.read", write="contacts.manage"):
    """A person the company deals with (synthetic in the demo)."""
    __tablename__ = "contacts"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    company: Mapped[str | None] = mapped_column(String(255), nullable=True)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
