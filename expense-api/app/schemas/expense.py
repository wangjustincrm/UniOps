"""Pydantic schemas for expense claims (EXP / MIL)."""
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, model_validator

# Rounding slack when checking that a line's three amounts agree. The clients
# emit toFixed(2) strings so they reconcile exactly; OCR-filled lines derive
# net as total - tax and can land a cent out.
_TOTALS_TOLERANCE = Decimal("0.01")


# ── Line item (EXP) ───────────────────────────────────────────────────────────

# OA.md 2.2, and the size of expense_line_items.description.
MAX_LINE_DESCRIPTION = 200


class LineItemCreate(BaseModel):
    # Edit only: the id of the saved line this one is, so the line keeps its id
    # (and its scanned receipt) across the delete-and-reinsert in update_claim.
    # Ignored on create and when it is not one of the claim's lines.
    id: Optional[uuid.UUID] = None
    line_number: int
    expense_date: date
    description: str
    budget_account_id: uuid.UUID
    budget_account_code: str
    budget_account_name: str
    cost_center_id: Optional[uuid.UUID] = None
    cost_center_name: Optional[str] = None
    total_amount: Decimal
    tax_amount: Decimal
    net_amount: Decimal
    tax_code: Optional[str] = None  # mdm tax_codes code (Phase 0-B2, ITC groundwork)
    # TRV period line — all four or none (see _period_line_is_whole)
    period_from: Optional[date] = None
    period_to: Optional[date] = None
    period_days: Optional[int] = None
    daily_rate: Optional[Decimal] = None
    # Amount on the uploaded invoice; caps total_amount when given
    invoice_amount: Optional[Decimal] = None

    @property
    def is_period(self) -> bool:
        return self.period_from is not None

    @model_validator(mode="after")
    def _description_fits(self):
        """Say so here: the column refuses it as a 500, which the browser shows
        only as "Failed to fetch" (ISS-0404)."""
        if len(self.description) > MAX_LINE_DESCRIPTION:
            raise ValueError(
                f"line {self.line_number}: the description is {len(self.description)} characters "
                f"long, at most {MAX_LINE_DESCRIPTION} are allowed")
        return self

    @model_validator(mode="after")
    def _period_line_is_whole(self):
        """A period line claims N days at a daily rate across a date range.

        Checked here because none of it needs the database: the four fields
        come together, N cannot exceed the days in the range, and the net is
        N x rate — recomputed, not trusted, for the same reason the totals are
        (see _amounts_must_reconcile). The cap on the rate itself depends on
        the expense policy and is applied in crud (_check_trv_lines).
        """
        fields = (self.period_from, self.period_to, self.period_days, self.daily_rate)
        if any(f is not None for f in fields) and any(f is None for f in fields):
            raise ValueError(
                f"line {self.line_number}: a date-range line needs from, to, days and daily rate")
        if self.is_period:
            if self.period_to < self.period_from:
                raise ValueError(f"line {self.line_number}: period ends before it starts")
            span = (self.period_to - self.period_from).days + 1
            if not 1 <= self.period_days <= span:
                raise ValueError(
                    f"line {self.line_number}: days claimed must be between 1 and "
                    f"{span} (the days from {self.period_from} to {self.period_to})")
            if self.daily_rate < 0:
                raise ValueError(f"line {self.line_number}: daily rate cannot be negative")
            expected = self.daily_rate * self.period_days
            if abs(self.net_amount - expected) > _TOTALS_TOLERANCE:
                raise ValueError(
                    f"line {self.line_number}: net_amount {self.net_amount} does not equal "
                    f"{self.period_days} days x {self.daily_rate} ({expected})")
            if self.expense_date != self.period_from:
                raise ValueError(
                    f"line {self.line_number}: expense_date must be the first day of the period")
        if self.invoice_amount is not None:
            if self.invoice_amount <= 0:
                raise ValueError(f"line {self.line_number}: invoice amount must be positive")
            # Strict: the total is computed (days x rate + tax), not read off
            # a receipt, so there is no rounding to allow for.
            if self.total_amount > self.invoice_amount:
                raise ValueError(
                    f"line {self.line_number}: total {self.total_amount} exceeds the invoice "
                    f"amount {self.invoice_amount}")
        return self

    @model_validator(mode="after")
    def _amounts_must_reconcile(self):
        """total = net + tax, server-side.

        The server took all three numbers on trust and summed each column
        independently (`_compute_totals_exp`), so a client that sent
        net=10 / tax=1 / total=1000 produced a claim that DISPLAYS as ten
        dollars of expense and PAYS a thousand — payment reads total_amount.
        The MIL path never had this hole: `_compute_totals_mil` recomputes each
        trip from distance x rate and explains in its docstring why it will not
        trust a client figure.

        Deliberately NOT a non-negative check. Negative lines are allowed on
        purpose across this codebase — 0/negative unit prices on PR/PO, credit
        and discount lines on GR/invoices — and refusing them here would break
        a refund line on an otherwise ordinary claim.
        """
        expected = self.net_amount + self.tax_amount
        if abs(self.total_amount - expected) > _TOTALS_TOLERANCE:
            raise ValueError(
                f"line {self.line_number}: total_amount {self.total_amount} does not equal "
                f"net_amount {self.net_amount} + tax_amount {self.tax_amount} ({expected})"
            )
        return self


class LineItemResponse(LineItemCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID


# ── Trip item (MIL) ───────────────────────────────────────────────────────────

class TripItemCreate(BaseModel):
    trip_number: int
    trip_date: date
    from_location: str
    to_location: str
    purpose: str
    is_round_trip: bool = False
    distance_km: Decimal
    rate_per_km: Decimal
    amount: Decimal
    budget_account_id: Optional[uuid.UUID] = None
    budget_account_code: Optional[str] = None
    budget_account_name: Optional[str] = None


class TripItemResponse(TripItemCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID


# ── Traveler (TRA) ────────────────────────────────────────────────────────────

class TravelerCreate(BaseModel):
    user_id: uuid.UUID
    user_name: str
    seq: int = 0


class TravelerResponse(TravelerCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID


# ── Attachment ────────────────────────────────────────────────────────────────

class AttachmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    file_id: str
    file_name: str
    file_size_bytes: int
    mime_type: Optional[str]
    uploaded_at: datetime
    line_item_id: Optional[uuid.UUID] = None
    source: Optional[str] = None


# ── Custom-form answer ────────────────────────────────────────────────────────

class CfmFieldValue(BaseModel):
    """One custom-form answer, labelled from the form's field_schema."""
    label: str
    value: str


# ── Approval event ────────────────────────────────────────────────────────────

class ApprovalEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    actor_id: uuid.UUID
    actor_name: str
    action: str
    comment: Optional[str]
    # Set on rows from expense_approval_events (payment, written by
    # finance-api); rows from the shared approval_events table (approval-api)
    # carry no status pair.
    from_status: Optional[str] = None
    to_status: Optional[str] = None
    step_idx: Optional[int] = None
    created_at: datetime


# ── Claim create / update ─────────────────────────────────────────────────────

class ExpenseClaimCreate(BaseModel):
    claim_type: str  # EXP | MIL | TRV | CFM*
    submission_date: date
    currency: str = "CAD"
    project_id: Optional[uuid.UUID] = None
    notes: Optional[str] = None
    purpose: Optional[str] = None
    # MIL only
    vehicle_description: Optional[str] = None
    vehicle_owned_by: Optional[str] = None  # self | company
    # TRV only
    travel_from_date: Optional[date] = None
    travel_to_date: Optional[date] = None
    travel_destination: Optional[str] = None
    travel_country: Optional[str] = None  # ISO alpha-2; NULL/"CA" = Canada
    # TRA only
    transport_modes: list[str] = []
    leave_from_date: Optional[date] = None
    leave_to_date: Optional[date] = None
    travelers: list[TravelerCreate] = []
    # TRV only — reference to an approved TRA
    travel_application_id: Optional[uuid.UUID] = None
    # TRV only — the traveler being reimbursed, when not the caller (filed on
    # their behalf by the TRA's applicant). Omitted = the caller.
    claimant_id: Optional[uuid.UUID] = None
    # Line items (EXP + TRV use line_items; MIL uses trip_items)
    line_items: list[LineItemCreate] = []
    trip_items: list[TripItemCreate] = []


class ExpenseClaimUpdate(BaseModel):
    submission_date: Optional[date] = None
    currency: Optional[str] = None
    project_id: Optional[uuid.UUID] = None
    notes: Optional[str] = None
    purpose: Optional[str] = None
    vehicle_description: Optional[str] = None
    vehicle_owned_by: Optional[str] = None
    travel_from_date: Optional[date] = None
    travel_to_date: Optional[date] = None
    travel_destination: Optional[str] = None
    travel_country: Optional[str] = None
    transport_modes: Optional[list[str]] = None
    leave_from_date: Optional[date] = None
    leave_to_date: Optional[date] = None
    travelers: Optional[list[TravelerCreate]] = None
    travel_application_id: Optional[uuid.UUID] = None
    line_items: Optional[list[LineItemCreate]] = None
    trip_items: Optional[list[TripItemCreate]] = None


# ── Action ────────────────────────────────────────────────────────────────────

class ExpenseActionRequest(BaseModel):
    # Literal, like PaActionRequest. A free-form string let any value through to
    # approval-api, which answered 409 for the unknown ones — a confusing way to
    # spell "that is not an action". `pay` is accepted here and rejected in the
    # handler with a pointer to POST /expenses/{id}/pay, which is a clearer
    # answer than a validation error for a verb that does exist.
    action: Literal["submit", "approve", "reject", "return", "recall", "cancel", "pay"]
    comment: Optional[str] = None
    # approve / return / reject: the approval step shown on the caller's page.
    # The engine refuses the decision once the document has moved past it, so
    # a dialog left open on an old page never decides the next step (ISS-0450).
    expected_step: Optional[int] = None


class PaymentRecordRequest(BaseModel):
    bank_account_id: uuid.UUID   # funding bank/card chosen in the modal


# ── Response ──────────────────────────────────────────────────────────────────

class ExpenseClaimResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    claim_number: str
    claim_type: str

    employee_id: uuid.UUID
    employee_name: str
    department_id: Optional[uuid.UUID]
    department_name: str

    submission_date: date
    currency: str
    project_id: Optional[uuid.UUID]
    notes: Optional[str]
    purpose: Optional[str]

    vehicle_description: Optional[str]
    vehicle_owned_by: Optional[str]
    total_km: Optional[Decimal]
    travel_from_date: Optional[date]
    travel_to_date: Optional[date]
    travel_destination: Optional[str]
    travel_country: Optional[str] = None
    transport_modes: list[str] = []
    leave_from_date: Optional[date] = None
    leave_to_date: Optional[date] = None
    travel_application_id: Optional[uuid.UUID] = None

    total_amount: Decimal
    tax_amount: Decimal
    net_amount: Decimal

    status: str
    approval_step_idx: int
    is_over_budget: bool

    submitted_at: Optional[datetime]
    approved_at: Optional[datetime]
    paid_at: Optional[datetime]

    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime

    line_items: list[LineItemResponse] = []
    trip_items: list[TripItemResponse] = []
    travelers: list[TravelerResponse] = []
    attachments: list[AttachmentResponse] = []
    approval_events: list[ApprovalEventResponse] = []
    # Custom-form claims only (detail endpoint). `notes` stays the stored JSON
    # blob — the edit form unpacks it — and these are what it means: the form,
    # each answer under its field label (as the PDF prints them), and the
    # employee's own remark. Showing `notes` raw put JSON on the page (ISS-0195).
    form_name: Optional[str] = None
    form_fields: Optional[list[CfmFieldValue]] = None
    user_notes: Optional[str] = None


class ExpenseClaimListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    claim_number: str
    claim_type: str
    employee_name: str
    department_name: str
    submission_date: date
    travel_destination: Optional[str] = None
    total_amount: Decimal
    net_amount: Decimal
    currency: str
    status: str
    is_over_budget: bool
    submitted_at: Optional[datetime]
    approved_at: Optional[datetime]
    created_at: datetime
    # Stamped per row by list_expenses — the list page renders its delete
    # affordance from this and holds no permission logic of its own.
    can_delete: bool = False
    # Same for the Cancel button (draft / returned claims, ISS-0327).
    can_cancel: bool = False


class ExpenseClaimListResponse(BaseModel):
    items: list[ExpenseClaimListItem]
    total: int
