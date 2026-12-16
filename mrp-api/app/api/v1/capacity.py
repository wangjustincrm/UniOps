"""Capacity rules CRUD (Phase 1B Task 1, design §6.4; min_output_qty +
per-week exceptions added by the weekly-MPS Task 3).

Plain master-data CRUD over `mrp_capacity_rules` — same shape as
app/api/v1/consignment.py's stock endpoints (require_permission deps, a
`_get_..._or_404` helper, Pydantic Create/Update/Response schemas). GET is
gated by `mrp.report.view`; POST/PATCH/DELETE by `mrp.param.write` (the same
key admin_sync's `/admin/wms-sync` uses — see
tests/test_permission_gates.py).

`limit_value` is Numeric(18,3); Pydantic (de)serializes Decimal as a JSON
string, never a float, so callers must always send/receive it quoted (e.g.
`"12"` in, `"12.000"` out) — see feedback_uniops_decimal_as_string.

`uom` stays a free string exactly as it already was for max_sku_count/
max_output_qty (there is no server-side enum here, nor was there before
this task) — it is pinned to `'KG'` by convention only, per this task's
brief: Phase 1B once shipped a KG/MT selector and it produced a silent
1000x error, so this task does not reopen unit selection.

`constraint_type` IS validated (`_validate_constraint_type`, fix round 1)
against the three values the resolvers in `app/services/capacity.py`
actually match on (`max_output_qty`, `max_sku_count`, `min_output_qty`), on
every create/update for both `/rules` and `/exceptions`. Originally shipped
as a bare unvalidated string (matching pre-existing behaviour for the first
two constraint types) — fixed after review flagged that a typo'd value
would be silently stored and then silently ignored by both resolvers, with
no signal to the caller that the rule/exception does nothing.

## min_output_qty <=  max_output_qty validation — judgment call

`min_output_qty` is a soft floor (see `app/services/mps_engine.py`'s
`CapacityLimits.min_output_qty` and `app/services/capacity.py`'s
`resolve_limits_for_week` docstrings) but a *standing rule* asserting
min > max for any moment both are simultaneously active is still just bad
data entry — nothing downstream could ever satisfy it. `_validate_min_max`
below rejects that at write time on `/rules` create+update.

Rules carry an effective window; two rules can overlap only partially. The
check here is: for every OTHER active rule of the opposite output-qty type
in the same (scope_type, scope_ref) whose window overlaps this rule's window
AT ALL (even partially, `effective_to=None` treated as unbounded), the
min value must not exceed the max value. This is correct specifically
because neither rule's `limit_value` varies within its own window — a
constant value that's fine for the *whole* overlap is equivalently fine for
*any* moment of it, so "windows overlap" and "the min/max conflict during
the overlap" reduce to the same single scalar comparison. A rule that is
(or would become) `is_active=False` is exempted — an inactive rule is not in
effect and cannot conflict with anything.

**Exceptions (`/capacity/exceptions`) deliberately do NOT get this same
check.** An exception's whole purpose is a single week's override, and the
brief's own example is exactly a case this check would wrongly block: a
factory with a standing `min_output_qty` rule declares a shutdown week via
a `max_output_qty=0` exception. That exception's value (0) is far below the
standing min — correct and intended for a shutdown, not an error — and
requiring the caller to *also* file a matching `min_output_qty=0` exception
for the same week just to satisfy a write-time gate would be exactly the
kind of hard-constraint behavior the brief says `min_output_qty` must never
exhibit. The soft-floor invariant ("never causes a capacity gap or a
rejected plan") is enforced where it actually matters — in the week-based
scheduler a later task wires up — not by rejecting an exception CRUD write.
"""
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.authz import require_permission
from app.core.deps import SessionDep
from app.models.capacity import MrpCapacityException, MrpCapacityRule

router = APIRouter(prefix="/capacity", tags=["capacity"])

ReadDep = Annotated[dict, Depends(require_permission("mrp.report.view"))]
WriteDep = Annotated[dict, Depends(require_permission("mrp.param.write"))]


# ── Schemas ──────────────────────────────────────────────────────────────


class CapacityRuleCreate(BaseModel):
    scope_type: str
    scope_ref: str | None = None
    constraint_type: str
    limit_value: Decimal
    uom: str | None = None
    effective_from: date
    effective_to: date | None = None
    is_active: bool = True


class CapacityRuleUpdate(BaseModel):
    scope_type: str | None = None
    scope_ref: str | None = None
    constraint_type: str | None = None
    limit_value: Decimal | None = None
    uom: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    is_active: bool | None = None


class CapacityRuleResponse(BaseModel):
    id: uuid.UUID
    scope_type: str
    scope_ref: str | None
    constraint_type: str
    limit_value: Decimal
    uom: str | None
    effective_from: date
    effective_to: date | None
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class CapacityExceptionCreate(BaseModel):
    week_start: date
    scope_type: str
    scope_ref: str | None = None
    constraint_type: str
    limit_value: Decimal
    uom: str | None = None
    reason: str | None = None
    is_active: bool = True


class CapacityExceptionUpdate(BaseModel):
    week_start: date | None = None
    scope_type: str | None = None
    scope_ref: str | None = None
    constraint_type: str | None = None
    limit_value: Decimal | None = None
    uom: str | None = None
    reason: str | None = None
    is_active: bool | None = None


class CapacityExceptionResponse(BaseModel):
    id: uuid.UUID
    week_start: date
    scope_type: str
    scope_ref: str | None
    constraint_type: str
    limit_value: Decimal
    uom: str | None
    reason: str | None
    is_active: bool

    model_config = {"from_attributes": True}


# ── Helpers ──────────────────────────────────────────────────────────────


async def _get_rule_or_404(db: SessionDep, rule_id: uuid.UUID) -> MrpCapacityRule:
    row = await db.get(MrpCapacityRule, rule_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="capacity rule not found")
    return row


async def _get_exception_or_404(db: SessionDep, exception_id: uuid.UUID) -> MrpCapacityException:
    row = await db.get(MrpCapacityException, exception_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="capacity exception not found")
    return row


_KNOWN_CONSTRAINT_TYPES = ("max_output_qty", "max_sku_count", "min_output_qty")

# Plain-word names for error messages, the same as the Capacity page shows
# (mrp/src/pages/capacity/capacityApi.ts). A message quoting "max_output_qty"
# or "scope_type='factory'" meant nothing to a planner (ISS-0420).
_CONSTRAINT_LABEL = {
    "max_output_qty": "Max output / week",
    "max_sku_count": "Max SKUs / week",
    "min_output_qty": "Minimum lot size",
}
_SCOPE_LABEL = {"factory": "Factory", "product": "Product", "product_family": "Product Family", "line": "Line"}
_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def _day(d: date) -> str:
    """2026-NOV-12, the date format every page uses."""
    return f"{d.year:04d}-{_MONTHS[d.month - 1]}-{d.day:02d}"


def _window(start: date, end: date | None) -> str:
    return f"{_day(start)} to {_day(end)}" if end else f"from {_day(start)}, no end date"


def _qty(v: Decimal) -> str:
    return f"{Decimal(v).normalize():,f}"


def _scope_text(scope_type: str, scope_ref: str | None) -> str:
    label = _SCOPE_LABEL.get(scope_type, scope_type)
    return f"{label} {scope_ref}" if scope_ref else label

# `product` joined the list when minimum lot sizes became per-product. The
# other two have always been schema-level allowances with no resolver behind
# them; they stay accepted so nothing that was storable stops being storable.
_KNOWN_SCOPE_TYPES = ("factory", "product", "product_family", "line")


def _validate_scope(scope_type: str, scope_ref: str | None) -> None:
    """422 on an unknown scope, and on a `product` rule with no material
    code: `resolve_min_lots` keys products by `scope_ref`, so a null one
    resolves for nobody -- a rule that looks saved and does nothing, the
    same silent failure `_validate_constraint_type` exists to prevent."""
    if scope_type not in _KNOWN_SCOPE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f'Unknown scope "{scope_type}". Use Factory, Product, Product Family or Line.',
        )
    if scope_type == "product" and not (scope_ref or "").strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A Product rule needs the product's material code.",
        )


async def _validate_product_min_lot(
    db: SessionDep,
    *,
    scope_type: str,
    constraint_type: str,
    limit_value: Decimal,
    effective_from: date,
    effective_to: date | None,
    is_active: bool,
) -> None:
    """Reject (422) a product minimum lot size larger than the FACTORY
    weekly ceiling active over the same window.

    `_validate_min_max` only ever compares within one scope, and products
    have no max of their own, so without this a 50 t lot could be filed
    against a 40 t week: no week could ever host it whole, and every month
    of that product would fall through to "produce late and warn". The rule
    is wrong at write time, so it is refused at write time.

    The engine still has to cope at run time (a factory rule can shrink
    afterwards, or a shutdown week can drop below the lot) -- it does, by
    letting capacity win and flagging the line."""
    if scope_type != "product" or constraint_type != "min_output_qty" or not is_active:
        return

    stmt = select(MrpCapacityRule).where(
        MrpCapacityRule.scope_type == "factory",
        MrpCapacityRule.scope_ref.is_(None),
        MrpCapacityRule.constraint_type == "max_output_qty",
        MrpCapacityRule.is_active.is_(True),
    )
    this_to = effective_to or date.max
    for other in (await db.execute(stmt)).scalars().all():
        other_to = other.effective_to or date.max
        if not (effective_from <= other_to and other.effective_from <= this_to):
            continue
        if limit_value > other.limit_value:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"The minimum lot size {_qty(limit_value)} is larger than the factory's "
                    f"Max output / week of {_qty(other.limit_value)} "
                    f"({_window(other.effective_from, other.effective_to)}). "
                    f"No single week could ever produce this lot."
                ),
            )


def _validate_constraint_type(constraint_type: str) -> None:
    """422 (never a silent no-op) on any `constraint_type` outside the
    three values `resolve_limits_for_week` (app/services/capacity.py)
    actually matches on. Before this check, a
    typo'd value (e.g. `'max_output_qtyy'`) was accepted and stored by both
    `/rules` and `/exceptions`, and then silently matched nothing in either
    resolver -- a rule or exception that looks saved in the UI/API response
    but does nothing, the exact class of silent failure this codebase keeps
    getting bitten by. No other constraint_type string exists anywhere in
    this repo (verified by grep before adding this), so this rejects
    nothing legitimate -- only genuinely unknown values."""
    if constraint_type not in _KNOWN_CONSTRAINT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f'Unknown constraint "{constraint_type}". '
                f"Use Max output / week, Max SKUs / week or Minimum lot size."
            ),
        )


_MIN_MAX_TYPES = ("min_output_qty", "max_output_qty")


async def _validate_min_max(
    db: SessionDep,
    *,
    scope_type: str,
    scope_ref: str | None,
    constraint_type: str,
    limit_value: Decimal,
    effective_from: date,
    effective_to: date | None,
    is_active: bool,
    exclude_id: uuid.UUID | None = None,
) -> None:
    """Reject (422) a create/update whose resulting min_output_qty would
    exceed a same-scope max_output_qty rule for any moment both are active
    — see this module's docstring for the overlap reasoning and why
    exceptions don't get this same check."""
    if constraint_type not in _MIN_MAX_TYPES or not is_active:
        return
    other_type = "max_output_qty" if constraint_type == "min_output_qty" else "min_output_qty"

    stmt = select(MrpCapacityRule).where(
        MrpCapacityRule.scope_type == scope_type,
        MrpCapacityRule.constraint_type == other_type,
        MrpCapacityRule.is_active.is_(True),
    )
    stmt = stmt.where(MrpCapacityRule.scope_ref.is_(None) if scope_ref is None else MrpCapacityRule.scope_ref == scope_ref)
    if exclude_id is not None:
        stmt = stmt.where(MrpCapacityRule.id != exclude_id)
    candidates = (await db.execute(stmt)).scalars().all()

    this_to = effective_to or date.max
    for other in candidates:
        other_to = other.effective_to or date.max
        if not (effective_from <= other_to and other.effective_from <= this_to):
            continue  # windows never overlap -- both rules can't be active at once
        min_val = limit_value if constraint_type == "min_output_qty" else other.limit_value
        max_val = other.limit_value if constraint_type == "min_output_qty" else limit_value
        if min_val > max_val:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"{_scope_text(scope_type, scope_ref)}: the minimum lot size {_qty(min_val)} "
                    f"would be larger than the Max output / week of {_qty(max_val)} on the dates "
                    f"both rules apply (this rule: {_window(effective_from, effective_to)}; "
                    f"other rule: {_window(other.effective_from, other.effective_to)})."
                ),
            )


# ── Endpoints ────────────────────────────────────────────────────────────


@router.get("/rules", response_model=list[CapacityRuleResponse])
async def list_rules(db: SessionDep, _: ReadDep):
    rows = (await db.execute(select(MrpCapacityRule).order_by(MrpCapacityRule.created_at))).scalars().all()
    return rows


@router.post("/rules", response_model=CapacityRuleResponse, status_code=status.HTTP_201_CREATED)
async def create_rule(body: CapacityRuleCreate, db: SessionDep, _: WriteDep):
    _validate_constraint_type(body.constraint_type)
    _validate_scope(body.scope_type, body.scope_ref)
    await _validate_product_min_lot(
        db, scope_type=body.scope_type, constraint_type=body.constraint_type,
        limit_value=body.limit_value, effective_from=body.effective_from,
        effective_to=body.effective_to, is_active=body.is_active,
    )
    await _validate_min_max(
        db, scope_type=body.scope_type, scope_ref=body.scope_ref,
        constraint_type=body.constraint_type, limit_value=body.limit_value,
        effective_from=body.effective_from, effective_to=body.effective_to,
        is_active=body.is_active,
    )
    row = MrpCapacityRule(**body.model_dump())
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


@router.patch("/rules/{rule_id}", response_model=CapacityRuleResponse)
async def update_rule(rule_id: uuid.UUID, body: CapacityRuleUpdate, db: SessionDep, _: WriteDep):
    row = await _get_rule_or_404(db, rule_id)
    updates = body.model_dump(exclude_unset=True)
    if "constraint_type" in updates:
        _validate_constraint_type(updates["constraint_type"])
    _validate_scope(updates.get("scope_type", row.scope_type),
                    updates.get("scope_ref", row.scope_ref))
    await _validate_product_min_lot(
        db,
        scope_type=updates.get("scope_type", row.scope_type),
        constraint_type=updates.get("constraint_type", row.constraint_type),
        limit_value=updates.get("limit_value", row.limit_value),
        effective_from=updates.get("effective_from", row.effective_from),
        effective_to=updates.get("effective_to", row.effective_to),
        is_active=updates.get("is_active", row.is_active),
    )
    await _validate_min_max(
        db,
        scope_type=updates.get("scope_type", row.scope_type),
        scope_ref=updates.get("scope_ref", row.scope_ref),
        constraint_type=updates.get("constraint_type", row.constraint_type),
        limit_value=updates.get("limit_value", row.limit_value),
        effective_from=updates.get("effective_from", row.effective_from),
        effective_to=updates.get("effective_to", row.effective_to),
        is_active=updates.get("is_active", row.is_active),
        exclude_id=row.id,
    )
    for field, value in updates.items():
        setattr(row, field, value)
    await db.commit()
    await db.refresh(row)
    return row


@router.delete("/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rule(rule_id: uuid.UUID, db: SessionDep, _: WriteDep):
    row = await _get_rule_or_404(db, rule_id)
    await db.delete(row)
    await db.commit()


# ── Endpoints: per-week exceptions ──────────────────────────────────────


@router.get("/exceptions", response_model=list[CapacityExceptionResponse])
async def list_exceptions(db: SessionDep, _: ReadDep):
    rows = (await db.execute(
        select(MrpCapacityException).order_by(MrpCapacityException.week_start)
    )).scalars().all()
    return rows


@router.post("/exceptions", response_model=CapacityExceptionResponse, status_code=status.HTTP_201_CREATED)
async def create_exception(body: CapacityExceptionCreate, db: SessionDep, _: WriteDep):
    _validate_constraint_type(body.constraint_type)
    row = MrpCapacityException(**body.model_dump())
    db.add(row)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"An exception already exists for the week of {_day(body.week_start)} "
                f"({_scope_text(body.scope_type, body.scope_ref)}, "
                f"{_CONSTRAINT_LABEL.get(body.constraint_type, body.constraint_type)})."
            ),
        ) from exc
    await db.refresh(row)
    return row


@router.patch("/exceptions/{exception_id}", response_model=CapacityExceptionResponse)
async def update_exception(exception_id: uuid.UUID, body: CapacityExceptionUpdate, db: SessionDep, _: WriteDep):
    row = await _get_exception_or_404(db, exception_id)
    updates = body.model_dump(exclude_unset=True)
    if "constraint_type" in updates:
        _validate_constraint_type(updates["constraint_type"])
    for field, value in updates.items():
        setattr(row, field, value)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another exception already exists for the same week, scope and constraint.",
        ) from exc
    await db.refresh(row)
    return row


@router.delete("/exceptions/{exception_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_exception(exception_id: uuid.UUID, db: SessionDep, _: WriteDep):
    row = await _get_exception_or_404(db, exception_id)
    await db.delete(row)
    await db.commit()
