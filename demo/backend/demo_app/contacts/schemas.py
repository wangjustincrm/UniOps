from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from uniops_base.sensitive import MaskedRead

from demo_app.contacts.models import Contact

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Email = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=255,
                                         pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
                  # how an import error says it (UX round 4 H2): "Email is not a valid address (name@company.com)"
                  Field(examples=["name@company.com"], json_schema_extra={"what": "address"})]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]


class ContactCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    email: Email
    phone: Short | None = None
    company: Name | None = None
    city: Short | None = None
    active: bool = True


class ContactUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name = None  # type: ignore[assignment]
    email: Email = None  # type: ignore[assignment]
    phone: Short | None = None
    company: Name | None = None
    city: Short | None = None
    active: bool = None  # type: ignore[assignment]


class ContactRead(MaskedRead):
    """A contact as the person may see it: the fields their field access hides are left out (P1.4)."""
    model_config = ConfigDict(from_attributes=True)
    masks = Contact
    id: int
    name: str
    email: str
    phone: str | None
    company: str | None
    city: str | None
    status: str
    active: bool
    owner_name: str | None = None
    org_unit_name: str | None = None
    version: int
    created_at: datetime
    created_by_name: str
    updated_at: datetime | None
    updated_by_name: str | None
