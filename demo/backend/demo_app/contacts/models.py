"""The contacts module's tables: contacts, and since P1.2 the companies they work for and a region tree the companies
sit in (Canada › Ontario › Toronto / Ottawa; Quebec › Montreal).

Contact opts in to data access (P1.2, `DataRules`): who sees which contacts is the rules of their roles and units
(Roles → a role → Data access). Its rule fields: the owner, the organization unit it is filed to, the city, its status, whether it
is enabled (`active`) and when it was made — each indexed (the start refuses a rule field without one) — and, since slice 3,
Company › Region: a field of the related company (one hop, through `company_id`). Slice 4: an organization unit carries
a Region (a unit attribute, N1), so a rule may say "Company › Region under my unit's region".

Field access (P1.4): phone, email, company and city may be restricted per role or unit (hidden, read-only); nothing
set, each is editable as before. Files (record files, docs/design/record-files.md §8): a person's files on a contact,
in `demo_record_files`; the pseudo-field `files` gives them the same levels."""
from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, Index, Integer, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from uniops_base.data_rules import ORG_UNIT_TREE, DataRules, RuleField, Through, UnitAttribute, unit_attribute
from uniops_base.entities import Audited, Deactivatable, Versioned
from uniops_base.field_access import AccessField, FieldAccess
from uniops_base.record_files import RecordFileMixin
from uniops_base.records import Record
from uniops_base.sensitive import declare
from uniops_base.tree import Hierarchical

from demo_app.contacts.permissions import DELETE, MANAGE, READ
from demo_app.db import DemoBase


# The states of the contact's workflow (workflow.py), also a rule field: which contacts a role sees, by their status.
STATUSES = (("lead", "Lead"), ("active", "Active"), ("archived", "Archived"))


class Region(Record, Hierarchical, Audited, DemoBase, record_type="contacts.region", label="Region", read=READ,
             write=MANAGE, title="name"):
    __tablename__ = "contact_regions"
    kind: Mapped[str] = mapped_column(String(40), nullable=False, default="region")
    name: Mapped[str] = mapped_column(String(120), nullable=False)


# N1: a unit's region (a node of the region tree); `me.unit_attr.region` in a rule
UNIT_REGION = unit_attribute(UnitAttribute("region", "Region", kind="tree", tree="contacts.region"))


class Company(Record, Audited, Versioned, DemoBase, record_type="contacts.company", label="Company", read=READ,
              write=MANAGE, title="name"):
    __tablename__ = "contact_companies"
    name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    region_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("contact_regions.id"), nullable=True, index=True)


class Contact(Record, DataRules, FieldAccess, Audited, Versioned, Deactivatable, DemoBase,
              record_type="contacts.contact",
              label="Contact", read=READ, write=MANAGE, delete=DELETE, title="name",
              rule_fields={
                  "owner_id": RuleField("Owner", kind="person"),
                  "org_unit_id": RuleField("Organization unit", kind="tree", tree=ORG_UNIT_TREE),
                  "company.region_id": RuleField("Company › Region", kind="tree", tree="contacts.region",
                                                 through=Through("contacts.company", "company_id")),
                  "city": RuleField("City", kind="text"),
                  "status": RuleField("Status", kind="enum", choices=STATUSES, role="state"),
                  "active": RuleField("Enabled", kind="bool", role="state"),  # judged by its value before a change
                  "created_at": RuleField("Created", kind="datetime"),
              },
              access_fields={"phone": AccessField("Phone"), "email": AccessField("Email"),
                             "company": AccessField("Company"), "city": AccessField("City"),
                             # a contact's files (record files): hidden = no Files tab, masked = names only
                             "files": AccessField("Files", pseudo=True)}):
    """A person the company deals with (synthetic in the demo)."""
    __tablename__ = "contacts"
    __table_args__ = (Index("ix_contacts_active", "active"), Index("ix_contacts_created_at", "created_at"),
                      Index("ix_contacts_status", "status"))

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    company: Mapped[str | None] = mapped_column(String(255), nullable=True)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    # how far we are with them: Lead, Active, Archived; changed by its workflow only (workflow.py). `active` is another
    # fact: whether the record is in use ("Enabled")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="lead")
    owner_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    org_unit_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)  # identity's unit (no FK:
    # another MetaData)
    company_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("contact_companies.id"), nullable=True,
                                                   index=True)


# record-pdf.md Q4: the phone is personal data — masked in every answer, the export and a print; the whole number only
# through the audited reveal ("eye"), for who may change contacts
declare(Contact, {"phone": "phone"}, reveal=MANAGE)


class ContactFile(RecordFileMixin, DemoBase):
    """A person's files on a contact (the module's one record-files table: record_type names the record type)."""
    __tablename__ = "demo_record_files"
