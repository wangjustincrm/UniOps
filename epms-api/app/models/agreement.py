"""ORM model for Purchase Agreement (AGR) — the blanket-PO replacement.

An agreement is the authorisation + price container for spend that must not go
through PR→PO→GR: house accounts (staff pick up at the vendor and the vendor
bills monthly) and contract-driven recurring / milestone payments. It is NOT an
order: it carries no quantities and is never received against.
"""
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import Date, ForeignKey, Integer, Numeric, String, Text, cast, literal
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKey


class PurchaseAgreement(UUIDPrimaryKey, TimestampMixin, Base):
    __tablename__ = "purchase_agreements"

    number: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    # house_account | recurring | milestone | deposit
    # deposit = OneTime (Deposit):一次性押金。无发票,凭协议附件直接起一张押金
    # Prepayment PA;协议结束对方退还(全额或部分),退还登记为 Settlement。
    agreement_type: Mapped[str] = mapped_column(String(20), nullable=False)

    contract_no: Mapped[str | None] = mapped_column(String(100), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(255), nullable=True)

    vendor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("business_partners.id", ondelete="RESTRICT"),
        nullable=False, index=True
    )
    vendor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # 供应商侧的账号/引用号。切换时把现有 Open PO 号登记于此,供应商无需改号,
    # 其发票上印的老号仍能解析到本协议(1B 的自动识别用)。
    vendor_reference: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)

    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_to: Mapped[date] = mapped_column(Date, nullable=False)
    # 过期后仍可匹配的宽限窗口 —— 月结账单总在期末之后才到(8/31 到期,9/3 来票)。
    grace_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default="30")

    # NTE 只预警不拦截(用户决策):这两列驱动进度条与阈值通知,不阻断任何写路径。
    not_to_exceed: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), nullable=True)
    consumed_amount: Mapped[Decimal] = mapped_column(
        Numeric(15, 2), nullable=False, server_default="0")

    # deposit 专用(ag10):押金额,即押金 PA 的金额(锁定,不可在 PA 上改)。
    # 其余类型必须为 NULL。
    deposit_amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), nullable=True)

    currency: Mapped[str] = mapped_column(String(10), nullable=False, server_default="CAD")
    tax_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    tax_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)

    department_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    budget_code: Mapped[str | None] = mapped_column(String(100), nullable=True)

    cost_center_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True)

    # ── recurring 专用(agreement_type='recurring' 时必填,其余类型必须为空) ──
    # weekly | monthly | quarterly | yearly | special_monthly
    # String(20) 而不是原来的 String(10):'special_monthly' 有 15 个字符,留在
    # 10 位上会在 INSERT 时被 Postgres 直接拒掉(不是截断,是 22001 报错)。
    recurring_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # 到票日。weekly=1..7(ISO,周一=1);其余=1..31,遇短月钳到月末。
    expected_invoice_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 1..12,仅 quarterly / yearly 使用。**不从 valid_from 推导** —— 很多季度账单
    # 按合同起始月走(起始月 2 月 → 2/5/8/11),而签订日未必等于账单周期起点。
    anchor_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 排期起始期(ag08):排期从这一天起生成,而不是从 valid_from。协议往往已经跑了
    # 一两年才进系统 —— 那些早期期次的票是在系统外付掉的,永远不会到这里来,却会
    # 一直挂 pending、被逾期扫描翻成 overdue、每天给负责人发催票信。
    # 期次网格本身仍按 valid_from 推,标签与季度/年度锚点保持合同的口径;这里只
    # 决定从哪一行开始留。NULL = 从 valid_from 起,即本列出现之前的行为。
    schedule_start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # special_monthly 专用:出账月份清单(1..12,升序去重)。季节性服务一年只跑
    # 其中几个月却按月开票 —— 用 monthly 排会给停工的月份也生成期次,那些期永远
    # 等不到发票,只会被逾期扫描每天催一遍。NULL = 该协议不是 special_monthly。
    active_months: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    expected_amount_per_period: Mapped[Decimal | None] = mapped_column(
        Numeric(15, 2), nullable=True)
    # 百分数:5.00 = ±5%。**NULL = 不做金额校验**(用户裁定 2026-08-13);
    # 显式 0 才是"必须分毫不差"。比对用发票**税前额**对 expected_amount_per_period
    # —— 两条规则都实现在 crud/agreement_schedule.py::claim_next_period,那里
    # 有完整理由。
    tolerance_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    overdue_after_days: Mapped[int | None] = mapped_column(
        Integer, nullable=True, server_default="7")

    # 协议责任人 —— NTE 预警与到期提醒的收件人。
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)

    # draft | in_review | returned | active | expired | closed | cancelled
    # "returned" is produced by the approval engine on a return action (see
    # approval-api/app/crud/engine.py "agr" entry) — EDITABLE_STATUSES accepts it.
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="draft", index=True)
    approval_step_idx: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)

    # ── Derived, for the Assistant's ontology (ISS-0002) ──────────────────────
    # The planner may not do arithmetic, so "how much of the NTE is left" and
    # "which expire within 30 days" need the answer to exist as a column.

    # NULL when there is no ceiling — "no limit", not "nothing left".
    @hybrid_property
    def remaining_amount(self) -> Decimal | None:
        if self.not_to_exceed is None:
            return None
        return self.not_to_exceed - (self.consumed_amount or Decimal("0"))

    @remaining_amount.inplace.expression
    @classmethod
    def _remaining_amount_expression(cls):
        return cls.not_to_exceed - cls.consumed_amount

    # Share of the ceiling used, percent rounded half up to one decimal (the
    # database's round() on numeric rounds half away from zero); NULL with no
    # ceiling or a ceiling of 0 (PRD draft AST-063, 2026-12-02).
    @hybrid_property
    def used_pct(self) -> Decimal | None:
        if not self.not_to_exceed:
            return None
        from decimal import ROUND_HALF_UP
        return ((self.consumed_amount or Decimal("0")) * 100 / self.not_to_exceed).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP)

    @used_pct.inplace.expression
    @classmethod
    def _used_pct_expression(cls):
        from sqlalchemy import case, func
        return case((cls.not_to_exceed > 0,
                     func.round(func.coalesce(cls.consumed_amount, 0) * 100 / cls.not_to_exceed, 1)),
                    else_=None)

    # Days from today (plant-local) to valid_to; negative once it has passed.
    # Grace days are NOT included — valid_to is the date on the agreement.
    @hybrid_property
    def days_until_expiry(self) -> int:
        from app.core.plant_time import plant_today as local_today
        return (self.valid_to - local_today()).days

    @days_until_expiry.inplace.expression
    @classmethod
    def _days_until_expiry_expression(cls):
        from app.core.plant_time import plant_today as local_today
        # date - date is an integer number of days in PostgreSQL. Bound when the
        # query is built, so it is today at the plant, not the server's UTC date.
        return cls.valid_to - cast(literal(local_today()), Date)
