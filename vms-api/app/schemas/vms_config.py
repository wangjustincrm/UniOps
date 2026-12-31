"""Pydantic schemas for VmsConfig (singleton, admin-managed)."""
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class NotificationContacts(BaseModel):
    """Shape of vms_config.notification_contacts JSONB (PRD §2.1.2.1)."""
    training_email: EmailStr | None = None
    ppe_email: EmailStr | None = None
    quality_email: EmailStr | None = None


class VmsConfigResponse(BaseModel):
    """Returned by GET /admin/config — full snapshot of the singleton."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    quality_manager_user_ids: list[uuid.UUID]
    notification_contacts: NotificationContacts
    health_questions: dict
    badge_templates: dict
    updated_at: datetime
    updated_by: uuid.UUID | None


class NotificationContactsUpdate(BaseModel):
    """Replaces notification_contacts (PUT /admin/notification-contacts).

    Either field can be `None` to clear it; sending the whole object replaces
    the existing one.
    """
    training_email: EmailStr | None = None
    ppe_email: EmailStr | None = None
    # Quality: emailed (with the Host) when an invitation visitor's health
    # declaration fails. Empty: the Host only.
    quality_email: EmailStr | None = None


# ── Health questionnaire template ───────────────────────────────────────────-

class HealthQuestionEntry(BaseModel):
    """One row in the health questionnaire template."""
    id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=500)
    fail_on: str = Field(default="yes", max_length=20)


class HealthQuestionsUpdate(BaseModel):
    """Replaces `vms_config.health_questions` atomically.

    Question `id`s must be unique within a template — the audit log relies
    on them as stable identifiers when answers are baked into declarations.
    """
    version: int = Field(default=1, ge=1)
    questions: list[HealthQuestionEntry] = Field(default_factory=list)


# ── SMTP settings ───────────────────────────────────────────────────────────-

class SmtpSettingsUpdate(BaseModel):
    """VMS outbound SMTP credentials.

    All fields optional — an entirely empty payload (or just `host=None`)
    causes vms-api to fall back to the shared `company_config` row used by
    EPMS / OA. Password isn't EmailStr (server URLs etc), and `from_email`
    accepts EmailStr only — that's the address recipients see.
    """
    host: str | None = Field(default=None, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    user: str | None = Field(default=None, max_length=255)
    password: str | None = Field(default=None, max_length=255)
    use_tls: bool | None = None
    from_email: EmailStr | None = None


class SmtpTestRequest(BaseModel):
    """POST /admin/smtp-test — send one test email using the current settings."""
    to_email: EmailStr


class SmtpTestResponse(BaseModel):
    delivered: bool
    detail: str


# ── Invitation email templates (VMS Admin → Email Templates) ────────────────-

def _one_line(v: str) -> str:
    if "\r" in v or "\n" in v:
        raise ValueError("The subject must be one line")
    return v


class EmailTemplatePlaceholder(BaseModel):
    name: str
    description: str
    # Allowed in the subject (system values only, never text typed outside).
    in_subject: bool


class EmailTemplateOut(BaseModel):
    key: str
    label: str
    recipients: str
    notes: str
    subject: str
    body: str
    # None: not applicable (the Host is the recipient, or gets a summary).
    copy_host: bool | None
    copy_area_supervisor: bool | None
    is_default: bool
    placeholders: list[EmailTemplatePlaceholder]
    default_subject: str
    default_body: str


class EmailTemplateDraft(BaseModel):
    """A subject and body to preview or test (not saved)."""
    model_config = ConfigDict(extra="forbid")
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=10000)

    _subject = field_validator("subject")(_one_line)


class EmailTemplateUpdate(EmailTemplateDraft):
    """Ignored where the template has no such copy (None in EmailTemplateOut)."""
    copy_host: bool | None = None
    copy_area_supervisor: bool | None = None


class EmailTemplatePreview(BaseModel):
    subject: str
    text: str
    html: str


class EmailTemplateTestResult(BaseModel):
    delivered: bool
    to_email: str | None
    detail: str


class EmailLogoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # The file's bytes, base64. 200 KB of bytes is about 273 000 characters.
    content_base64: str = Field(min_length=1, max_length=300_000)


class EmailLogoOut(BaseModel):
    content_type: str
    size: int
    data_base64: str


# ── Privacy notice (public registration form, /my-visit) ────────────────────-

class PrivacyNoticeOut(BaseModel):
    text: str
    # 0: the default notice (none saved yet). Goes up by one on every save.
    version: int
    updated_at: datetime | None
    is_default: bool


class PrivacyNoticeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=4000)


# ── Invitations release switch (VMS Admin → Invitations) ───────────────────-

class InvitationsPilotUser(BaseModel):
    id: uuid.UUID
    # Empty when the id is no longer in the users table.
    name: str
    email: str
    is_active: bool


class InvitationsSwitchOut(BaseModel):
    mode: Literal["off", "pilot", "on"]
    pilot_users: list[InvitationsPilotUser]


class InvitationsSwitchUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["off", "pilot", "on"]
    # Kept in every mode; used only in 'pilot'.
    pilot_user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
