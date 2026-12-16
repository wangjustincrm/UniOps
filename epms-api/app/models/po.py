"""ORM models for Purchase Order (PO) and its line items."""
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, case, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKey


class PurchaseOrder(UUIDPrimaryKey, TimestampMixin, Base):
    __tablename__ = "purchase_orders"

    number: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    # 1=Raw Materials, 2=Consumables, 3=Spare Parts, 4=Service, 5=Fixed Assets,
    # 6=Project-Related (the UI's own label; this comment used to say "Software")
    type: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="draft", index=True)
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="CAD")

    subtotal: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=Decimal("0"))
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False, default=Decimal("0"))
    # mdm-api tax_codes.code snapshot — which code produced tax_rate (NULL = legacy)
    tax_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=Decimal("0"))
    total: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=Decimal("0"))

    vendor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("business_partners.id", ondelete="RESTRICT"),
        nullable=False, index=True
    )
    vendor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_prepaid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    budget_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    expected_delivery: Mapped[date | None] = mapped_column(Date, nullable=True)
    delivery_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Buyer-supplied detail, filled in by hand after an NC import. NC owns
    # `notes` (it rewrites it every sync with its own memo plus [NC Paid] /
    # [NC Closed] markers), so buyer text needs a column of its own.
    # nc_purchase_sync/writer.py must never add these to its UPDATE lists.
    buyer_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Incoterms = a code (picked from Admin → Incoterms Settings, which also
    # says whether the term leaves freight / customs clearance to us) plus a
    # named place. `incoterms` is the PLACE ("CRM", "Arbuckle, CA"); before
    # migration pf01 it held both as free text. Required on a raw-material NC
    # PO's Edit Details save (api.v1.po.update_imported_details).
    incoterms_code: Mapped[str | None] = mapped_column(String(10), nullable=True)
    incoterms: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # PRD §3.12.1 "defaulted from vendor; overridable" (ISS-0087). Same codes as
    # vendors.payment_terms. NULL (older and NC-mirrored POs) = the vendor's.
    payment_terms: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Set only when a buyer-initiated edit changes tax_rate (see crud.po.
    # update_imported_details). nc_purchase_sync/writer.py reads this as "the
    # tax rate was set by hand" and, while it is non-null, keeps the stored
    # tax_rate instead of NC's incoming value, re-deriving tax_amount/total
    # from NC's fresh subtotal. Editing unrelated fields (Incoterms, a line's
    # Supplier Item ID, ...) must NOT stamp this column.
    buyer_edited_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # NC ERP provenance (NULL for non-NC POs)
    source: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    nc_source_pk: Mapped[str | None] = mapped_column(String(50), nullable=True)

    approval_step_idx: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # ── Sign-off (NC-imported POs) ────────────────────────────────────────
    # A workflow of its own, deliberately kept orthogonal to `status`:
    # nc_purchase_sync/writer.py rewrites `status` on EVERY sync from NC's
    # forderstatus, so anything parked there is gone by the next run. These
    # columns are never in the writer's UPDATE lists.
    #
    # The value domain is the approval engine's standard one (draft →
    # submitted → in_review → approved / returned / rejected / cancelled)
    # because the engine writes these literals itself; the engine reaches
    # them through _DOC_META's status_attr / step_attr indirection. The UI
    # renders them as Not started / Awaiting signature / Signed.
    signoff_status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="draft", index=True
    )
    signoff_step_idx: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    signoff_submitted_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    signoff_submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    signoff_signatures: Mapped[list["PoSignoffSignature"]] = relationship(
        "PoSignoffSignature", back_populates="po",
        cascade="all, delete-orphan", lazy="selectin",
        order_by="PoSignoffSignature.step_idx",
    )

    # Source PR (optional — PO can be created without a PR)
    pr_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_requests.id", ondelete="RESTRICT"),
        nullable=True, index=True
    )
    pr_number: Mapped[str | None] = mapped_column(String(30), nullable=True)

    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )

    # Place order tracking (set when Procurement Officer places the order)
    place_order_method: Mapped[str | None] = mapped_column(String(10), nullable=True)   # "email" | "online"
    place_order_email_to: Mapped[str | None] = mapped_column(String(255), nullable=True)
    place_order_reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    placed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The PO email to the vendor did not go out (ISS-0386): when the last try
    # failed and why. Both NULL once an email is sent (Resend Email clears them).
    vendor_email_failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    vendor_email_error: Mapped[str | None] = mapped_column(String(255), nullable=True)

    line_items: Mapped[list["PoLineItem"]] = relationship(
        "PoLineItem", back_populates="po", cascade="all, delete-orphan", lazy="selectin",
        order_by="PoLineItem.sort_order"
    )

    # ── Facts for the Assistant (query side only), each from the one place the
    # code decides it (ISS-0036, ISS-0058, ISS-0060).
    @hybrid_property
    def three_way_matched(self) -> bool | None:
        return None

    @three_way_matched.inplace.expression
    @classmethod
    def _three_way_matched_expression(cls):
        # Matched and since paid still counts (ISS-0036); the PA gate keeps
        # three_way_matched itself, through crud.po.
        from app.core.po_facts import three_way_match_passed
        return three_way_match_passed(cls.id)

    # Not "has_invoice": PoResponse already has that field, filled from the PO
    # object, and a hybrid of the same name reads None on an instance.
    @hybrid_property
    def invoiced(self) -> bool | None:
        return None

    @invoiced.inplace.expression
    @classmethod
    def _invoiced_expression(cls):
        from app.core.po_facts import has_invoice
        return has_invoice(cls.id)

    @hybrid_property
    def has_pa(self) -> bool | None:
        return None

    @has_pa.inplace.expression
    @classmethod
    def _has_pa_expression(cls):
        # The same test the Create PA task uses (crud.task): any PA paying this
        # PO, primary or not. payment_applications.po_id alone misses every PO
        # after the first on a multi-PO PA.
        from app.crud.pa_links import po_ids_with_pa
        return cls.id.in_(po_ids_with_pa())

    # ── Day counts for the Assistant, by the database (PRD draft AST-063,
    # 2026-12-02). Plant-local today (UI-DATE-003), bound when the query is built.

    # Days past the expected delivery date of a PO still waiting for goods
    # (issued or partially received); empty otherwise.
    @hybrid_property
    def days_past_delivery(self) -> int | None:
        return None

    @days_past_delivery.inplace.expression
    @classmethod
    def _days_past_delivery_expression(cls):
        from sqlalchemy import and_, cast as sa_cast, literal
        from app.core.plant_time import plant_today
        today = plant_today()
        return case((and_(cls.status.in_(("issued", "partially_received")),
                          cls.expected_delivery < today),
                     sa_cast(literal(today), Date) - cls.expected_delivery), else_=None)

    # Expected delivery minus the date the source PR needed the goods by:
    # positive = later than needed. Empty without either date.
    @hybrid_property
    def delivery_vs_required_days(self) -> int | None:
        return None

    @delivery_vs_required_days.inplace.expression
    @classmethod
    def _delivery_vs_required_days_expression(cls):
        from sqlalchemy import select
        from app.models.pr import PurchaseRequest
        required = (select(PurchaseRequest.required_by)
                    .where(PurchaseRequest.id == cls.pr_id).scalar_subquery())
        return cls.expected_delivery - required

    # The plant dates of the first and the latest goods receipt that count
    # (collected, confirmed, discrepancy — crud.gr.COUNTED_GR_STATUSES).
    @hybrid_property
    def first_received_on(self) -> date | None:
        return None

    @first_received_on.inplace.expression
    @classmethod
    def _first_received_on_expression(cls):
        return _receipt_day(cls, func.min)

    @hybrid_property
    def last_received_on(self) -> date | None:
        return None

    @last_received_on.inplace.expression
    @classmethod
    def _last_received_on_expression(cls):
        return _receipt_day(cls, func.max)

    # Days from the source PR's final approval to this PO's creation, plant
    # dates; empty without a source PR or before it was approved (AST-066).
    @hybrid_property
    def pr_to_po_days(self) -> int | None:
        return None

    @pr_to_po_days.inplace.expression
    @classmethod
    def _pr_to_po_days_expression(cls):
        from sqlalchemy import cast as sa_cast, literal, select
        from app.core.plant_time import plant_tz_name
        from app.models.approval import ApprovalEvent
        tz = literal(plant_tz_name())
        approved = (select(func.max(ApprovalEvent.created_at))
                    .where(ApprovalEvent.document_type == "pr", ApprovalEvent.document_id == cls.pr_id,
                           ApprovalEvent.action == "approve")
                    .correlate_except(ApprovalEvent).scalar_subquery())
        return (sa_cast(func.timezone(tz, cls.created_at), Date)
                - sa_cast(func.timezone(tz, approved), Date))


def _receipt_day(po_cls, pick):
    from sqlalchemy import cast as sa_cast, literal, select
    from app.core.plant_time import plant_tz_name
    from app.crud.gr import COUNTED_GR_STATUSES
    from app.models.gr import GoodsReceipt
    day = sa_cast(func.timezone(literal(plant_tz_name()), GoodsReceipt.received_at), Date)
    return (select(pick(day)).where(GoodsReceipt.po_id == po_cls.id,
                                    GoodsReceipt.status.in_(COUNTED_GR_STATUSES))
            .scalar_subquery())


class PoLineItem(UUIDPrimaryKey, Base):
    __tablename__ = "po_line_items"

    po_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_orders.id", ondelete="CASCADE"),
        nullable=False, index=True
    )
    pr_line_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pr_line_items.id", ondelete="SET NULL"),
        nullable=True
    )
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    material_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    supplier_item_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Free-text sample requirement asked of the vendor, e.g. "500 g" / "2 ea".
    sample: Mapped[str | None] = mapped_column(String(100), nullable=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(15, 4), nullable=False)
    unit: Mapped[str] = mapped_column(String(30), nullable=False)
    # NUMERIC(15,5), not (15,2): NC quotes to five decimals and the ERP's own
    # line amount cannot be reproduced from a price rounded to cents — 319 of
    # 4,944 production lines disagreed, by 43,256 in total. line_total below
    # stays at 2: that one is money. See alembic ak01_nc_price_scale5.
    unit_price: Mapped[Decimal] = mapped_column(Numeric(15, 5), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    received_qty: Mapped[Decimal] = mapped_column(Numeric(15, 4), nullable=False, default=Decimal("0"))
    # The ERP's own planned arrival date for THIS line
    # (NCSC.PO_ORDER_B.DPLANARRVDATE), brought across by the NC purchase sync.
    #
    # Line level, not header: NC lets each line carry its own date and real
    # orders do (PO-009-2603-01's two lines differ), which is why this is not
    # the header's `expected_delivery`. NULL for UniOps-native POs, where the
    # hand-entered header date is the only date there is — so readers fall
    # back to the header and treat "neither" as unknown rather than as today.
    planned_arrival_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    nc_source_pk: Mapped[str | None] = mapped_column(String(50), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    po: Mapped["PurchaseOrder"] = relationship("PurchaseOrder", back_populates="line_items")

    # What is still owed on this line, as a quantity and as a share of what was
    # ordered. Not stored: both follow from qty and received_qty, and a stored
    # copy would be one more thing for the GR path to keep in step.
    #
    # They exist for the assistant. "Not yet fully received" and "less than 10%
    # still outstanding" compare two columns of the same row, and its query
    # language compares a column to a literal, nothing else. Without these the
    # planner fetched every line and left the filtering to the narrator, which
    # did it in its head over the first 100 rows — all of them milk — and
    # answered "none" where 44 orders qualified.
    #
    # Negative when more arrived than was ordered (NC allows over-receipt), so
    # "fully received" is outstanding_qty <= 0, not = 0.
    @hybrid_property
    def outstanding_qty(self) -> Decimal:
        return self.qty - (self.received_qty or Decimal("0"))

    @outstanding_qty.inplace.expression
    @classmethod
    def _outstanding_qty_expression(cls):
        return cls.qty - func.coalesce(cls.received_qty, 0)

    # The value still to arrive on this line: the outstanding quantity (never
    # below zero — over-receipt owes nothing) × unit price, to the cent. By the
    # database, not the Assistant's model (PRD draft AST-063, 2026-12-02).
    @hybrid_property
    def outstanding_value(self) -> Decimal:
        left = max(self.qty - (self.received_qty or Decimal("0")), Decimal("0"))
        return (left * self.unit_price).quantize(Decimal("0.01"))

    @outstanding_value.inplace.expression
    @classmethod
    def _outstanding_value_expression(cls):
        left = func.greatest(cls.qty - func.coalesce(cls.received_qty, 0), 0)
        return func.round(left * cls.unit_price, 2)

    # Percent, 0-100, of the ordered quantity not yet received. NULL for a line
    # ordered at quantity zero, where a share of nothing has no meaning — and a
    # NULL is excluded by any comparison, which is the right reading.
    @hybrid_property
    def outstanding_pct(self) -> Decimal | None:
        if not self.qty:
            return None
        return (self.qty - (self.received_qty or Decimal("0"))) * 100 / self.qty

    @outstanding_pct.inplace.expression
    @classmethod
    def _outstanding_pct_expression(cls):
        return case(
            (cls.qty > 0,
             (cls.qty - func.coalesce(cls.received_qty, 0)) * 100 / cls.qty),
            else_=None,
        )

    @property
    def nc_sourced(self) -> bool:
        """Whether the ERP put this line here.

        On a mirrored PO this is the whole distinction between a line NC owns —
        description, quantity and price rewritten from the ERP on every sync —
        and one a buyer added on this side for a charge NC has no way to carry
        (a one-off mould/tooling quote the supplier wants on the signed PO).
        The mirror sets nc_source_pk on everything it writes, so a NULL is the
        record of human authorship. No extra column, and nothing to keep in
        step: the two facts cannot drift apart because they are one fact.

        False for every line of a UniOps-native PO, where it is true but
        uninteresting — the whole document is hand-entered.
        """
        return self.nc_source_pk is not None
