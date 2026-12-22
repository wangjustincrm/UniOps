"""Pydantic schemas for Company Config."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

# 共享邮箱地址的基础校验。写坏地址不会回落到逐人发送 —— 该角色的通知会在
# 3 次 SMTP 重试后静默消失,所以必须在写入端就拦下来。
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ── Sub-config schemas ──────────────────────────────────────────────────────

class WorkflowConfig(BaseModel):
    escalation_threshold_cad: float = 60000
    po_low_value_bypass_enabled: bool = False
    po_low_value_bypass_cad: float = 5000
    approval_reminder_days: int = 2
    approval_auto_escalation_days: int = 5
    # NOTE: `over_budget_mode` is the single source of truth on
    # BudgetAdminConfig (admin panel → Budget Config). Do NOT re-add it here.
    consolidate_gm_opm_approval: bool = True


class PdfTemplateSettings(BaseModel):
    show_logo: bool = True
    header_note: str = ""
    footer_note: str = ""
    show_terms: bool = False
    terms_text: str = ""


class PdfTemplates(BaseModel):
    pr: PdfTemplateSettings = PdfTemplateSettings()
    po: PdfTemplateSettings = PdfTemplateSettings()
    gr: PdfTemplateSettings = PdfTemplateSettings()
    pa: PdfTemplateSettings = PdfTemplateSettings()


class ServiceGrSlaConfig(BaseModel):
    # Two rungs only. The GM/OPM and Finance Manager rungs were configurable but
    # never wired to anything, so they were removed rather than left as knobs
    # that do nothing.
    reminder_days: int = 1
    manager_escalation_days: int = 3


class GrNotificationSlaConfig(BaseModel):
    reminder_days: int = 1
    manager_escalation_days: int = 3


class PrepaymentConfig(BaseModel):
    max_prepayment_pct: float = 100
    settlement_sla_days: int = 5
    settlement_manager_escalation_days: int = 3
    settlement_gm_opm_escalation_days: int = 5
    block_po_closure_on_unsettled: bool = True


class BudgetAdminConfig(BaseModel):
    yellow_threshold_pct: float = 80
    red_threshold_pct: float = 100
    over_budget_mode: str = "fm_gm_opm"   # fm_gm_opm | fm_only | allow | hard_block
    # Fiscal years selectable in "New Budget Plan" / plan filter dropdowns.
    # Edited in Portal → Budget Config so finance can add e.g. 2028 in advance
    # without a code change. Stored as a sorted list of distinct integers.
    # NB: The system assumes fiscal year == calendar year. Date→fiscal-year
    # derivation across services uses `date.year` directly — there are no
    # configurable start/end month boundaries.
    available_fiscal_years: list[int] = [2024, 2025, 2026, 2027]


class CollectionConfig(BaseModel):
    collection_required: bool = True
    reminder_days: int = 2
    manager_escalation_days: int = 4
    fm_alert_days: int = 7


class WorkflowNodeDef(BaseModel):
    id: str
    label: str
    role: str


class WorkflowDefs(BaseModel):
    pr: list[WorkflowNodeDef] = []
    po: list[WorkflowNodeDef] = []
    pa: list[WorkflowNodeDef] = []


# ── Custom Roles ─────────────────────────────────────────────────────────────

class CustomRoleCreate(BaseModel):
    code: str = Field(pattern=r'^[a-z][a-z0-9_]{1,48}[a-z0-9]$', description="snake_case role code, immutable after creation")
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)


class CustomRoleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    is_active: bool | None = None


class CustomRoleResponse(BaseModel):
    code: str
    name: str
    description: str
    is_active: bool


# ── Role Permissions ─────────────────────────────────────────────────────────

class RolePermissionsUpdate(BaseModel):
    """Map of role_code → {permission_key: bool}.  Only supplied roles/perms are updated."""
    permissions: dict[str, dict[str, bool]]


# ── Main config ─────────────────────────────────────────────────────────────

class ConfigUpdate(BaseModel):
    """All fields optional — PATCH semantics."""
    name: str | None = None
    tagline: str | None = None
    module_taglines: dict[str, str] | None = None
    logo_data_url: str | None = None
    logo_file_name: str | None = None
    delivery_address: str | None = None
    timezone: str | None = None

    @field_validator("name", "delivery_address")
    @classmethod
    def _not_blank(cls, v: str | None, info) -> str | None:
        # Both are needed: the company name everywhere, the delivery address as
        # the default on POs (PORTAL.md §5.2, EPMS PO-007; ISS-0431). Leaving
        # the field out (None) still means "unchanged".
        if v is not None and not v.strip():
            label = "Company name" if info.field_name == "name" else "Delivery address"
            raise ValueError(f"{label} is required.")
        return v

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, v: str | None) -> str | None:
        from app.core.plant_time import is_valid_timezone
        if v is not None and not is_valid_timezone(v):
            raise ValueError(f"Unknown time zone: {v!r} (use an IANA name such as America/Toronto)")
        return v

    default_theme: str | None = None

    @field_validator("default_theme")
    @classmethod
    def _valid_theme_id(cls, v: str | None) -> str | None:
        # The ids live in packages/shell (THEMES); the server only checks the
        # shape. An id the web apps do not know falls back to the default there.
        import re
        if v is not None and not re.fullmatch(r"[a-z0-9-]{1,32}", v):
            raise ValueError("Theme id must be 1-32 lowercase letters, digits or dashes")
        return v

    default_currency: str | None = None
    enabled_currencies: list[str] | None = None
    custom_currencies: list[dict[str, Any]] | None = None

    vendor_categories: list[str] | None = None
    # Incoterms Settings — the complete list (validated and normalised in
    # api.v1.config.update_config; a code may be deactivated, never removed).
    incoterms_terms: list[dict[str, Any]] | None = None

    mfa_enabled: bool | None = None
    password_expiry_days: int | None = None

    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_use_tls: bool | None = None
    smtp_from: str | None = None

    # PO-to-vendor SMTP (falls back to smtp_* above when unset).
    po_smtp_host: str | None = None
    po_smtp_port: int | None = None
    po_smtp_user: str | None = None
    po_smtp_password: str | None = None
    po_smtp_use_tls: bool | None = None
    po_smtp_from: str | None = None

    po_email_subject: str | None = None
    po_email_body: str | None = None
    pdf_templates: dict[str, Any] | None = None

    workflow_config: dict[str, Any] | None = None
    # dept_gm_opm_mapping / dept_supervisor_enabled / dept_director_mapping
    # write paths all retired now (2026-07-16, approval routing phase 3 Task
    # 3b): expense-api's invoice_list.py — the last live consumer of
    # dept_gm_opm_mapping — switched to approval-api's approval_dept_routing
    # in b2f7dc8, so nothing reads any of these three JSONBs anymore outside
    # epms-api's own frozen-snapshot comments and the PMS import tool's
    # reconstruct.py snapshot read. Columns + read schema (ConfigResponse)
    # kept for rollback / reconstruct.py per Global Constraints — just no
    # longer writable via the admin API.
    service_gr_sla: dict[str, Any] | None = None
    gr_notification_sla: dict[str, Any] | None = None
    prepayment_config: dict[str, Any] | None = None
    budget_admin_config: dict[str, Any] | None = None
    collection_config: dict[str, Any] | None = None
    remittance_config: dict[str, Any] | None = None
    role_management: dict[str, Any] | None = None
    workflow_defs: dict[str, Any] | None = None
    role_permissions: dict[str, Any] | None = None
    custom_roles: list[dict[str, Any]] | None = None
    email_templates: dict[str, Any] | None = None
    notification_settings: dict[str, Any] | None = None

    @field_validator("notification_settings")
    @classmethod
    def _validate_role_shared_mailboxes(
        cls, v: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """Validate role_shared_mailboxes when present; leave the rest free-form."""
        if v is None or "role_shared_mailboxes" not in v:
            return v
        mapping = v["role_shared_mailboxes"]
        if mapping is None:
            return v
        if not isinstance(mapping, dict):
            raise ValueError("role_shared_mailboxes must be an object mapping role code to email address")
        for role, addr in mapping.items():
            if not isinstance(role, str):
                raise ValueError("role_shared_mailboxes keys must be role codes (strings)")
            if not isinstance(addr, str):
                raise ValueError(
                    f"role_shared_mailboxes['{role}']: mailbox address must be a string"
                )
            stripped = addr.strip()
            # 空串 = 显式清空该角色的映射,合法。
            if stripped and not _EMAIL_RE.match(stripped):
                raise ValueError(
                    f"role_shared_mailboxes['{role}']: '{addr}' is not a valid email address"
                )
        return v


class ConfigResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    tagline: str
    module_taglines: dict[str, Any]
    logo_data_url: str | None
    logo_file_name: str | None
    delivery_address: str
    timezone: str = "America/Toronto"
    timezone_choices: list[str] = []
    default_theme: str = "uniops"

    default_currency: str
    enabled_currencies: list[str]
    custom_currencies: list[dict[str, Any]]

    vendor_categories: list[str]
    # Effective list: the stored one, or the Incoterms 2020 defaults while
    # nothing has been stored (crud.po_fee.effective_terms).
    incoterms_terms: list[dict[str, Any]] = []

    mfa_enabled: bool
    password_expiry_days: int | None

    # 3-way match tolerance (percent). Exposed as float so the frontend gets a
    # clean JSON number (Decimal would serialize as a string). Drives the invoice
    # match pass/exception UI so it stops hardcoding 5%.
    invoice_match_tolerance_pct: float = 5.0

    smtp_host: str | None
    smtp_port: int | None
    smtp_user: str | None
    smtp_password: str | None
    smtp_use_tls: bool | None
    smtp_from: str | None

    po_smtp_host: str | None = None
    po_smtp_port: int | None = None
    po_smtp_user: str | None = None
    po_smtp_password: str | None = None
    po_smtp_use_tls: bool | None = None
    po_smtp_from: str | None = None

    po_email_subject: str
    po_email_body: str
    pdf_templates: dict[str, Any]

    workflow_config: dict[str, Any]
    dept_gm_opm_mapping: dict[str, Any]
    dept_supervisor_enabled: dict[str, Any]
    dept_director_mapping: dict[str, Any]
    service_gr_sla: dict[str, Any]
    gr_notification_sla: dict[str, Any]
    prepayment_config: dict[str, Any]
    budget_admin_config: dict[str, Any]
    collection_config: dict[str, Any]
    remittance_config: dict[str, Any]
    role_management: dict[str, Any]
    workflow_defs: dict[str, Any]
    role_permissions: dict[str, Any]
    custom_roles: list[dict[str, Any]]
    email_templates: dict[str, Any]
    notification_settings: dict[str, Any]

    updated_at: datetime
    updated_by: uuid.UUID | None

    # PATCH only: outcome of re-aligning in-flight over-budget PRs after a
    # Budget Config save ("ok: N …" / "failed: …"); None when not attempted.
    over_budget_resync: str | None = None
    # PATCH only, when workflow_defs was saved: in-flight documents carried over
    # to the saved chains — {"summary", "realigned": [...], "errors": [...]}.
    workflow_realign: dict[str, Any] | None = None
