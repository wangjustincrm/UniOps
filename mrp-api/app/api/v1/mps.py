"""MPS run API (design §2.0/§6.5; weekly since the 2026-08-12 rework).

Wires the pure `app/services/mps_engine.py::generate_mps` to real data:

1. **Demand** — a confirmed forecast version's monthly net requirement per
   material, computed exactly the way `GET /net-requirement` does (this
   module reuses that endpoint's own helpers — `_generate_months` and
   `_load_forecast_by_material` from `app/api/v1/net_requirement.py`, plus
   `compute_net_requirements`/`get_opening_stock_breakdown` from
   `app/services/net_requirement.py` — rather than re-deriving the
   opening-stock math a second time; see that module's docstring for the
   formulas). Demand stays MONTHLY (design D1: the sales forecast is not
   weekly) — the engine is what turns a demand month into weeks. Only
   months with `net_requirement > 0` become a `DemandItem` — a material
   whose opening stock already covers every month's forecast never appears
   in the generated MPS at all.

2. **Capacity** — `app/services/capacity.py::resolve_limits_for_week`,
   resolved **per week**, including that week's `MrpCapacityException`
   overrides (a maintenance week is `max_output_qty=0`). The engine takes a
   `limits_for_week(week) -> CapacityLimits` callable, but it is a pure
   synchronous function and the resolver is async, so `_week_limits_lookup`
   pre-resolves every week the run can possibly touch (see
   `_planning_weeks`) into a dict and hands the engine a lookup over it. A
   week the engine asks for that is NOT in that dict raises loudly rather
   than degrading to "unlimited": a silent unlimited week would produce a
   plan that ignores a shutdown.

   This replaced a month-based `resolve_effective_rules` resolved ONCE at
   `horizon_start_month` and applied to the whole horizon. Both had to move
   in the same change — a monthly ceiling still feeding a weekly engine is
   roughly 4x the real weekly capacity and looks perfectly replaced from the
   outside (migration `mrp10b` deactivates the standing rules for the same
   reason).

3. **Shelf life** — `app.services.mdm_client.resolve_shelf_life`, imported
   here as a bare name — not accessed via the `mdm_client` module — so tests
   can `monkeypatch.setattr(mps, "resolve_shelf_life", ...)` without ever
   reaching real mdm-api, the same idiom `app/api/v1/consignment.py` uses
   for `lookup_lot` (see that module's docstring). A material missing from
   mdm-api's response (or mdm-api being unreachable entirely) resolves to
   `None` — the engine's fail-safe "never pre-build an unknown shelf life"
   behavior, not a hang or a 5xx.

   Because that fail-safe silently degrades pre-build to "never move", and
   because ERP's `exp` field has never been verified to be populated for
   finished goods (design §9), **the generate/recalculate summary names
   every product it planned with no shelf life on record**:
   `stats["no_shelf_life"] = [{"code", "name"}]` (design §7). A plan that
   cannot pre-build anything now says so instead of just looking
   capacity-tight.

## A run snapshots the calendar it was generated under

`week_calendar_mode` and `production_lead_weeks` are stored ON THE RUN at
generate time. `GET /runs/{id}`, `POST .../recalculate` and
`PATCH .../lines/{id}` all read them back off the run and NEVER off the
current `mrp_planning_params` row or the request body. Changing the
factory's week definition must not reshape a plan somebody has already
reviewed or released — design §5.4 states this to the planner in the
settings UI, and this module is where it is actually true.

`POST /runs` requires the forecast version to be `status='confirmed'`
(409 otherwise) — this module always plans off "the confirmed forecast",
never a still-editable draft, so a run's demand basis can't shift out from
under a planner mid-review. This mirrors `forecast.py`'s own
draft/immutable status contract, just from the read side.

A run's `status` starts `'draft'` and only ever advances to `'released'` via
`POST .../confirm-release` (this module doesn't use the `'confirmed'` status
value the model reserves — no endpoint here produces it). A released run is
immutable: `POST .../recalculate`, `PATCH .../lines/{id}`, and a second
`POST .../confirm-release` all 409 once `status='released'`.

## Locked lines

A planner locks a line to say "this production is committed, do not move
it". `recalculate_run` rebuilds each locked row into a
`mps_engine.WeeklyLine(locked=True)` and passes it to `generate_mps`, which
seeds it into its week's load (via `pack_bucket`'s `preloaded`) and
subtracts its quantity from the matching `(material_code, demand_month)`
demand BY WEEK, leaving the open remainder to be re-planned. The engine
echoes the locked line back byte for byte. This module therefore must NOT
drop the whole `(material_code, demand_month)` demand key the way the
month-based version did — that deleted the un-locked remainder.

Two consequences this module is responsible for:

- **A `capacity_gap` line cannot be locked** (422 from
  `PATCH .../lines/{id}`). The engine deliberately DROPS locked gap lines: a
  gap is derived data that this very run recomputes, and echoing a stale one
  double-counts the demand. If the API let a planner lock one anyway, the
  next recalculate would silently clear that row's `locked_by_planner`,
  `manual_adjusted` and demand-context snapshot. Refusing the lock up front
  is the only version of this a planner can see. (The alternative
  considered — re-applying the lock by `(material_code, demand_month)` —
  is not well defined weekly: one demand month spans several lines, so it
  would re-lock an arbitrary different row.)
- Fields the pure engine has no concept of (`manual_adjusted`, the
  `demand_forecast`/`opening_stock` snapshot) are carried across the
  recalculate by `(material_code, demand_month, plan_week_start)` — the
  full slot identity, because weekly a `(material, demand_month)` pair
  spans several lines and keying on the pair alone would copy one line's
  flags onto another's.

## Frozen months (FR-MPS-09)

`create_run` copies the production of the first N months from the plan in
force and starts planning after them. `recalculate_run` keeps the run's OWN
copy of those months (`_frozen_until(run)`, the number stored on the run, not
today's setting): the rows stay in the table untouched, the engine is told
about them as `locked`, and planning starts after the zone exactly as it does
in `create_run`. Being frozen is not a planner lock, so `locked_by_planner`
keeps whatever value the line already had.

`confirm-release` deletes EVERY prior `demand_type='mps'` row in
`mrp_demands` — system-wide, regardless of which `forecast_version_id`
produced it — before inserting this run's own rows. This is deliberately
not scoped to "runs of the same forecast_version_id": multiple
`ForecastVersion`s can be `confirmed` at once (outlook snapshots coexist —
see `app/models/forecast.py`), but that is a forecasting-side fact only.
Regardless of how many forecast versions are confirmed, only one MPS
lineage is meant to be live/released at a time (design §8, "one active
released plan") — releasing a new run always replaces whichever plan was
previously active, even one built off a different confirmed outlook.
Scoping the delete to `run.forecast_version_id` would leave a prior
release's rows behind forever whenever it was built off a different
version_id, silently double-counting demand. So the delete is unconditional
across all `demand_type='mps'` rows; other demand types (should any exist
later) are untouched. (The UI is responsible for warning a planner before
releasing a run that was built off a non-latest confirmed outlook — this
endpoint itself does not block or check outlook recency.) Every row written
carries `plan_week_start` alongside `demand_month` (= the line's
`plan_week_month`) for Phase 1C's material explosion.

`capacity_gap=True` lines are NEVER written to `mrp_demands`. A gap line is
an *unmet-demand exception* for a human to resolve (add capacity / adjust
the plan), not a booked production order — per `mps_engine.py`'s own
docstring, it "does not consume any week's capacity ledger". Writing it as
ordinary `demand_type='mps'` demand would make Phase 1C's material
explosion over-procure raw materials for production that literally cannot
happen this cycle. The line is still persisted as an `MrpMpsLine` (visible
in the run detail/report) — only the `mrp_demands` materialization skips it.
Once a planner resolves the gap and regenerates, a placed line flows through
normally on the next release.

Permission keys (identity-api/scripts/seed_authz.py, `mrp` app):
`mrp.run.execute` gates generate/recalculate/line-edit; `mrp.report.view`
gates the read; `mrp.proposal.confirm` gates release.
"""
import uuid
from collections.abc import Callable
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func as sa_func, select

from app.api.v1.net_requirement import _generate_months, _load_forecast_by_material
from app.api.v1.params import DEFAULT_FROZEN_MONTHS, FROZEN_MONTHS_KEY, get_param
from app.core.authz import require_permission
from app.core.deps import BearerToken, SessionDep
from app.core.plant_time import plant_today, to_plant
from app.models.demand import MrpDemand
from app.models.forecast import ForecastLine, ForecastVersion
from app.models.mps import MrpMpsLine, MrpMpsRun
from app.services import mps_export
from app.services.capacity import resolve_limits_for_week, resolve_min_lots
from app.services.mdm_client import resolve_material_names, resolve_shelf_life
from app.services.mps_engine import (
    CapacityLimits, DemandItem, WeeklyLine, _placement_allowed, generate_mps,
)
from app.services.net_requirement import compute_net_requirements, get_opening_stock_breakdown
from app.services.numbering import next_timestamped_no
from app.services.week_calendar import (
    WEEK_MODES, owning_month, shift_weeks, week_label, week_start_of, weeks_of_month,
)

router = APIRouter(prefix="/mps", tags=["mps"])

RunDep = Annotated[dict, Depends(require_permission("mrp.run.execute"))]
ReportDep = Annotated[dict, Depends(require_permission("mrp.report.view"))]
ConfirmDep = Annotated[dict, Depends(require_permission("mrp.proposal.confirm"))]

_XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# design §6.8 "保质期的 1/3" — a product may be pre-built up to 1/3 of its
# shelf life early by default when the caller doesn't specify a margin.
DEFAULT_SAFETY_MARGIN_FRACTION = Decimal("0.3333")

# design §2.6 — four weeks replaces the month-based engine's one-month
# default, i.e. roughly the same distance ahead, expressed in weeks. Mirrors
# MrpMpsRun.production_lead_weeks' own server_default.
DEFAULT_PRODUCTION_LEAD_WEEKS = 4

# app/api/v1/params.py's only whitelisted key today. WEEK_MODES[0]
# ('iso_thursday') is the fallback when the row has never been written --
# the same default `MrpMpsRun.week_calendar_mode` and mrp10a carry.
_WEEK_CALENDAR_MODE_KEY = "week_calendar_mode"

# Arbitrary fixed key identifying "this table" for the run_no generation
# advisory lock -- combined with a hash of the specific prefix (i.e. the
# horizon start month) at the call site, see app/services/numbering.py's
# docstring, so two simultaneous POST /runs for the SAME horizon month
# never compute the same "next number" from a stale read and collide on
# run_no's unique constraint (see project_uniops_document_number_collision,
# project memory), while two runs for DIFFERENT horizon months never wait
# on each other -- different bases, no possible collision.
# pg_advisory_xact_lock auto-releases at commit/rollback.
_RUN_NO_LOCK_KEY = 778899221


# ── Schemas ──────────────────────────────────────────────────────────────


class MpsRunCreate(BaseModel):
    forecast_version_id: uuid.UUID
    safety_margin_fraction: Decimal | None = None
    # WEEKS production is scheduled ahead of a demand month -- fed straight
    # into mps_engine.generate_mps's lead_weeks param. None (omitted) means
    # "use the default" (DEFAULT_PRODUCTION_LEAD_WEEKS), matching
    # safety_margin_fraction's own contract. Bounded 0-52 server-side
    # (design §2.6): the UI already clamps to this range, but a direct API
    # caller must not be able to pass -1 (which would schedule production
    # AFTER its demand month) or a lead longer than the horizon.
    #
    # There is deliberately NO `week_calendar_mode` field: the mode is a
    # factory-wide planning parameter (PUT /params/week_calendar_mode), not
    # a per-run choice. The run records whichever value was in force.
    production_lead_weeks: int | None = Field(default=None, ge=0, le=52)


class MpsLineResponse(BaseModel):
    id: uuid.UUID
    material_code: str
    demand_month: str
    # The week this line is scheduled in, its owning month under the RUN's
    # stored week_calendar_mode (denormalized on the row, never recomputed
    # on read), and a rendered label for that mode ('2026-W32 · Aug 3–9' /
    # 'Aug W2 · Aug 8–14'). `week_label` is the only one computed on read:
    # it is pure presentation derived from the two stored values, so there
    # is nothing for it to drift against.
    plan_week_start: date
    plan_week_month: str
    week_label: str
    # How many whole weeks earlier than its lead-shifted target week this
    # line landed. **This -- not `is_prebuild` -- is the field that answers
    # "is this line early".** `is_prebuild` asks a strictly narrower
    # question (did the production cross into an EARLIER month than the
    # demand's own bucket), so ordinary levelling inside the demand's own
    # month reads `weeks_early > 0, is_prebuild=False`. See
    # mps_engine.WeeklyLine's field comments.
    weeks_early: int
    qty: Decimal
    is_prebuild: bool
    prebuild_reason: str | None
    shelf_life_ok: bool
    capacity_gap: bool
    locked_by_planner: bool
    manual_adjusted: bool
    status: str
    # Demand context (design: Production Plan matrix) -- snapshotted onto
    # MrpMpsLine at generate/recalculate time (mrp07 migration) so a
    # released run's numbers never drift as live inventory moves afterward,
    # and GET .../{id} doesn't pay a full net-requirement rollforward on
    # every read. `_line_response` reads these straight off the line,
    # defaulting NULL (pre-mrp07 lines) to 0 -- never a live recompute.
    demand_forecast: Decimal = Decimal("0")
    opening_stock: Decimal = Decimal("0")
    # Minimum lot size (mrp11). `surplus_qty` is the part of `qty` that
    # exceeds the net requirement because the batch was rounded up to a whole
    # lot -- real production, released to 1C and purchased for.
    # `carry_in_qty` is how much of this month was already covered by an
    # earlier month's surplus; a month covered in FULL comes back as a
    # qty-0 line with `covered_by_carry`, so the matrix can still show it.
    surplus_qty: Decimal = Decimal("0")
    carry_in_qty: Decimal = Decimal("0")
    # The WHOLE earlier surplus on hand when this month starts, the part it
    # does not need included (`_carried_in`). The matrix and the Excel export
    # show Available = opening_stock + this (ISS-0408, FR-PLN-01).
    carry_in_available_qty: Decimal = Decimal("0")
    covered_by_carry: bool = False
    late_production: bool = False
    surplus_expiry_risk: bool = False
    below_min_lot: bool = False
    # True when the run's production_lead_weeks called for production to
    # have already started (the target week was clamped to the current
    # week) -- see mps_engine.generate_mps's pipeline docstring, step 2.
    lead_shortfall: bool = False


class MpsRunResponse(BaseModel):
    id: uuid.UUID
    run_no: str
    forecast_version_id: uuid.UUID
    horizon_start_month: str
    horizon_months: int
    status: str
    safety_margin_fraction: Decimal
    generated_by: uuid.UUID | None
    stats: dict | None
    # Snapshotted at generate time and never re-read from the current
    # planning parameters -- see this module's docstring, "A run snapshots
    # the calendar it was generated under".
    production_lead_weeks: int
    week_calendar_mode: str
    # The week grid this run was planned on (0=Monday .. 6=Sunday). Read it
    # instead of the current planning parameter: a released plan keeps the
    # columns it was released with.
    week_start_dow: int = 0
    # How many months were frozen when this run was generated, and the last
    # month that covers. Frozen means "materials already purchased": those
    # weeks are copied from the live released plan and cannot be replanned.
    # Both are snapshots -- changing the setting must not silently unfreeze
    # a plan somebody is already buying against.
    frozen_months: int = 0
    frozen_until_month: str | None = None
    # Plan versioning (mrp12): `is_default` marks THE plan in force -- the
    # one whose lines 1C purchases against and the one a new run inherits
    # its frozen zone from. Globally exactly one.
    is_default: bool = False
    released_at: datetime | None = None


class MpsRunDetailResponse(MpsRunResponse):
    lines: list[MpsLineResponse]


class CapacityOccupancyWeek(BaseModel):
    week_start: date
    week_month: str
    week_label: str
    used_sku_count: int
    used_qty: Decimal
    max_sku_count: int | None
    max_output_qty: Decimal | None


class WeekGridEntry(BaseModel):
    """One column of the run's time axis -- see `_compute_week_grid`'s
    docstring for the exact construction (mirrors `mps_export.py`'s own
    `week_grid`, byte-for-byte, so the on-screen matrix and the xlsx export
    can never disagree on which weeks exist). A week with zero lines still
    gets an entry -- consumers (the Production Plan matrix, Task 10's
    WeekDrawer) must derive "which weeks exist" from THIS list, never from
    `lines` alone, or a maintenance week (zero lines by construction) would
    vanish from the axis with no header left to click to un-mark it."""
    week_start: date
    week_month: str
    label: str


class MpsRunSummaryResponse(BaseModel):
    """One row of the version picker. **No lines**: the picker is
    navigation, and a run carries thousands of them."""
    id: uuid.UUID
    run_no: str
    horizon_start_month: str
    horizon_months: int
    status: str
    is_default: bool
    released_at: datetime | None
    created_at: datetime
    stats: dict | None


class MpsDiffCell(BaseModel):
    """One matrix cell whose planned quantity changed between two versions."""
    material_code: str
    plan_week_start: date
    before: Decimal
    after: Decimal
    delta: Decimal


class MpsDiffSummary(BaseModel):
    products_changed: int
    weeks_changed: int
    total_delta: Decimal


class MpsRunDiffResponse(BaseModel):
    run_id: uuid.UUID
    baseline_run_id: uuid.UUID | None
    baseline_run_no: str | None
    # "active" | "previous" | "explicit" | None — which baseline was used, so
    # the screen can name it rather than leaving the reader to guess whether
    # they are looking at a comparison against the live plan or against
    # whatever came before this one.
    baseline_kind: str | None = None
    cells: list[MpsDiffCell]
    summary: MpsDiffSummary


class MpsRunGetResponse(MpsRunDetailResponse):
    # Computed on read, never stored -- always reflects the capacity rules
    # and week exceptions currently on file, not a snapshot from generation
    # time. (The run's week GRID -- `week_grid` below -- is also computed on
    # read rather than stored, but it is NOT live in the same sense: it is
    # fully determined by the run's own frozen `horizon_start_month`/
    # `horizon_months`/`week_calendar_mode` plus which weeks its OWN lines
    # landed on, none of which change after generation, so recomputing it on
    # every read is just avoiding a redundant stored copy -- a released
    # plan's columns do not shift. What capacity_occupancy measures those
    # columns against is the part that is deliberately live: "am I over the
    # ceiling I have today" is the question a planner is asking when they
    # look.)
    capacity_occupancy: list[CapacityOccupancyWeek]
    week_grid: list[WeekGridEntry]


class MpsLineUpdate(BaseModel):
    qty: Decimal | None = None
    # A week START date on the RUN's own grid -- `update_line` 422s anything
    # else (a Wednesday under an ISO mode, the 9th under month_fixed). An
    # off-grid date would put the line in a "week" no capacity resolver,
    # occupancy rollup or export column can ever match.
    plan_week_start: date | None = None
    locked_by_planner: bool | None = None


# ── Helpers ──────────────────────────────────────────────────────────────


def _sub_to_uuid(payload: dict) -> uuid.UUID | None:
    sub = payload.get("sub")
    if not sub:
        return None
    try:
        return uuid.UUID(sub)
    except ValueError:
        return None


async def _get_version_or_404(db: SessionDep, version_id: uuid.UUID) -> ForecastVersion:
    version = await db.get(ForecastVersion, version_id)
    if version is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="forecast version not found")
    return version


async def _get_run_or_404(db: SessionDep, run_id: uuid.UUID) -> MrpMpsRun:
    run = await db.get(MrpMpsRun, run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MPS run not found")
    return run


async def _get_line_or_404(db: SessionDep, run_id: uuid.UUID, line_id: uuid.UUID) -> MrpMpsLine:
    line = await db.get(MrpMpsLine, line_id)
    if line is None or line.run_id != run_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MPS line not found")
    return line


def _require_not_released(run: MrpMpsRun) -> None:
    if run.status == "released":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"MPS run {run.run_no} is already released and immutable",
        )


async def _load_lines(db: SessionDep, run_id: uuid.UUID) -> list[MrpMpsLine]:
    rows = (await db.execute(
        select(MrpMpsLine)
        .where(MrpMpsLine.run_id == run_id)
        .order_by(MrpMpsLine.plan_week_start, MrpMpsLine.material_code)
    )).scalars().all()
    return rows


async def _load_intent_lines(db: SessionDep, version: ForecastVersion) -> list[ForecastLine]:
    """This version's frozen intent-product rows (Task 4) — filtered purely
    on the frozen `is_intent` column, NEVER by re-deriving from the material
    code via `is_intent_code()`. That's the whole reason `freeze_outlook`
    (`app/services/demand_series.py`) writes `is_intent`/`intent_name` onto
    each `ForecastLine` at freeze time instead of joining `mrp_intent_products`
    here: a snapshot must stay self-explanatory even after its intent code is
    later bound to a real material or dropped, and those are exactly the rows
    a code-prefix guess would get wrong. Restricted to the version's current
    horizon the same way `_load_forecast_by_material` is (a line surviving
    outside the horizon after an edit shouldn't surface here either)."""
    months = set(_generate_months(version.horizon_start_month, version.horizon_months))
    rows = (await db.execute(
        select(ForecastLine).where(
            ForecastLine.version_id == version.id, ForecastLine.is_intent.is_(True),
        )
    )).scalars().all()
    return [line for line in rows if line.month in months]


def _skipped_intent_stats(intent_lines: list[ForecastLine]) -> list[dict]:
    return [
        {"code": l.material_code, "name": l.intent_name, "qty": str(l.qty)}
        for l in intent_lines
    ]


async def _build_demand_items(
    db: SessionDep, version: ForecastVersion, exclude_codes: frozenset[str] = frozenset(),
) -> list[DemandItem]:
    """Same net-requirement computation `GET /net-requirement` performs (see
    module docstring) — only positive net requirement becomes demand.
    `exclude_codes` (the version's intent-product material codes, see
    `_load_intent_lines`) are skipped entirely — an intent product has no
    real ERP material, so it must never reach the planning engine or a
    persisted `MrpMpsLine`."""
    months = _generate_months(version.horizon_start_month, version.horizon_months)
    by_material = await _load_forecast_by_material(db, version.id, months)

    demands: list[DemandItem] = []
    for material_code, forecast_cells in by_material.items():
        if material_code in exclude_codes:
            continue
        forecast_by_month = {m: forecast_cells.get(m, Decimal("0")) for m in months}
        breakdown = await get_opening_stock_breakdown(db, material_code)
        for row in compute_net_requirements(forecast_by_month, breakdown.opening_stock):
            if row.net_requirement > 0:
                demands.append(DemandItem(
                    material_code=material_code, demand_month=row.month, qty=row.net_requirement,
                ))
    return demands


async def _resolve_frozen_months(db: SessionDep) -> int:
    """The frozen-zone length currently in force, for a run being generated
    NOW. Every other endpoint reads it off the run."""
    value = await get_param(db, FROZEN_MONTHS_KEY, DEFAULT_FROZEN_MONTHS)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 24:
        return DEFAULT_FROZEN_MONTHS
    return value


def _frozen_until(run: MrpMpsRun) -> str | None:
    """Last month this run treats as frozen, or None when nothing is.

    Derived from the run's own `created_at` and stored `frozen_months`, so
    it is fixed for the life of the run: a plan generated in August with
    three months frozen still says "through October" when it is reopened in
    November. Anything else would quietly unfreeze weeks whose materials
    have already been bought."""
    if not run.frozen_months:
        return None
    return _shift_month(to_plant(run.created_at).strftime("%Y-%m"), run.frozen_months - 1)


def _in_frozen_zone(line: "MrpMpsLine | WeeklyLine", frozen_until: str | None) -> bool:
    """Is this line frozen PRODUCTION? A gap or a zero-quantity "covered" line
    makes nothing, so there is nothing bought against it to protect."""
    return (frozen_until is not None and line.plan_week_month <= frozen_until
            and not line.capacity_gap and line.qty > 0)


def _frozen_weekly_line(l: MrpMpsLine) -> WeeklyLine:
    """A stored frozen line as the engine's committed production. The engine
    books its week, takes its quantity off the demand it re-plans, and places
    nothing else in the zone (see `_first_plannable_week`)."""
    return WeeklyLine(
        material_code=l.material_code, demand_month=l.demand_month,
        plan_week_start=l.plan_week_start, plan_week_month=l.plan_week_month,
        qty=l.qty, is_prebuild=l.is_prebuild, weeks_early=l.weeks_early,
        prebuild_reason=l.prebuild_reason, shelf_life_ok=l.shelf_life_ok,
        capacity_gap=False, locked=True, lead_shortfall=l.lead_shortfall,
        surplus_qty=l.surplus_qty, carry_in_qty=l.carry_in_qty,
        covered_by_carry=l.covered_by_carry,
        late_production=l.late_production,
        surplus_expiry_risk=l.surplus_expiry_risk,
        below_min_lot=l.below_min_lot,
    )


def _first_plannable_week(current_week: date, frozen_until: str | None,
                          mode: str, start_dow: int) -> date:
    """The floor `generate_mps` schedules from: the current week, or the first
    week of the first month after the frozen zone when that is later."""
    if frozen_until is None:
        return current_week
    liquid_start = weeks_of_month(_shift_month(frozen_until, 1), mode, start_dow=start_dow)[0]
    return max(current_week, liquid_start)


def _shift_month(month: str, delta: int) -> str:
    year, mon = (int(part) for part in month.split("-"))
    index = year * 12 + (mon - 1) + delta
    y, m0 = divmod(index, 12)
    return f"{y:04d}-{m0 + 1:02d}"


async def _resolve_week_start_dow(db: SessionDep) -> int:
    """The factory-wide week start day currently in force, for a run being
    generated NOW. Every other endpoint reads it off the RUN instead, the
    same rule `_resolve_week_mode` follows: the grid a released plan was
    drawn on must not move when somebody edits a setting."""
    value = await get_param(db, "week_start_dow", 0)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


async def _resolve_week_mode(db: SessionDep) -> str:
    """The factory-wide week definition currently in force, for a run being
    generated NOW. Every other endpoint reads the mode off the RUN instead
    (module docstring). An unrecognised stored value is refused rather than
    defaulted: `week_calendar.py` refuses to guess for exactly the same
    reason, and a typo'd mode silently reverting to `iso_thursday` would
    re-bucket the whole factory's plan with no signal."""
    mode = await get_param(db, _WEEK_CALENDAR_MODE_KEY, WEEK_MODES[0])
    if mode not in WEEK_MODES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"planning parameter {_WEEK_CALENDAR_MODE_KEY} is {mode!r}, "
                   f"which is not one of {WEEK_MODES}; fix it before generating a plan",
        )
    return mode


def _month_span(first: str, last: str) -> list[str]:
    """Every 'YYYY-MM' from `first` to `last` inclusive (empty if reversed)."""
    start = int(first[:4]) * 12 + int(first[5:7]) - 1
    end = int(last[:4]) * 12 + int(last[5:7]) - 1
    return [f"{i // 12:04d}-{i % 12 + 1:02d}" for i in range(start, end + 1)]


def _last_month(version: ForecastVersion) -> str:
    """The last month the plan covers: late production may go up to here."""
    return _generate_months(version.horizon_start_month, version.horizon_months)[-1]


def _planning_weeks(current: date, demand_months: list[str], mode: str,
                    start_dow: int) -> list[date]:
    """Every week `generate_mps` can possibly ask `limits_for_week` about.

    The engine only ever touches weeks `>= current_week` (a bucket canvas is
    filtered on it, and the backward walk breaks the moment it steps before
    it), and never later than the last week of the LATEST bucket month or of
    the plan's own last month (`_last_month`), whichever is later. A
    bucket month is the owning month of a lead-shifted target week, and a
    target is never later than the last week of its own demand month --
    whose owning month is that demand month by construction. So the upper
    bound is the last month of the horizon, and the lower bound is the current
    week's own owning month (the clamp puts every overdue demand there, and
    the backward walk can travel down to it from a much later bucket).

    Returned in ascending order, deduplicated. Under the ISO modes a week
    owned by month M can START in M-1, which is exactly why this iterates
    `weeks_of_month` per month rather than stepping days.
    """
    here = owning_month(current, mode, start_dow=start_dow)
    first = min([here] + demand_months)
    last = max([here] + demand_months)
    weeks: set[date] = set()
    for month in _month_span(first, last):
        weeks.update(w for w in weeks_of_month(month, mode, start_dow=start_dow)
                     if w >= current)
    return sorted(weeks)


async def _week_limits_lookup(
    db: SessionDep, weeks: list[date],
) -> Callable[[date], CapacityLimits]:
    """Pre-resolve `weeks` and hand back the pure lookup `generate_mps`
    wants. The engine is synchronous by design (no DB, no clock), so the
    async resolver cannot be called from inside it.

    A miss raises rather than returning unlimited capacity. `_planning_weeks`
    is supposed to be a superset of what the engine asks for; if that ever
    stops being true, the failure must be a loud 500 naming the week, not a
    plan that quietly ignores a shutdown week because nobody resolved it.
    """
    table = {week: await resolve_limits_for_week(db, week) for week in weeks}

    def _for_week(week: date) -> CapacityLimits:
        try:
            return table[week]
        except KeyError:  # pragma: no cover -- guard, see docstring
            raise RuntimeError(
                f"no capacity resolved for the week of {week.isoformat()}; "
                "_planning_weeks did not cover what the engine asked for"
            ) from None

    return _for_week


def _target_week(demand_month: str, lead_weeks: int, current: date, mode: str,
                 start_dow: int) -> date:
    """`generate_mps`'s step 2, for one demand month: the last week of the
    demand month shifted back `lead_weeks`, never before `current`. Kept in
    step with the engine deliberately -- `update_line` needs the same target
    to recompute `weeks_early` for a hand-moved line."""
    standard = shift_weeks(weeks_of_month(demand_month, mode, start_dow=start_dow)[-1],
                           -lead_weeks, mode, start_dow=start_dow)
    return current if standard < current else standard


def _weeks_between(earlier: date, later: date, mode: str, start_dow: int) -> int:
    """Whole week steps from `earlier` up to `later` on this mode's grid; 0
    if `earlier` is not before `later`. Walks with `shift_weeks` rather than
    dividing a day difference by 7 -- under `month_fixed` a week is 1-7 days
    long, so day arithmetic gives the wrong count."""
    if earlier >= later:
        return 0
    steps = 0
    week = earlier
    while week < later:
        week = shift_weeks(week, 1, mode, start_dow=start_dow)
        steps += 1
        if steps > 5000:  # pragma: no cover -- off-grid input would never terminate
            raise RuntimeError(
                f"{earlier.isoformat()} is not on the {mode} week grid leading to "
                f"{later.isoformat()}")
    return steps


async def _next_run_no(db: SessionDep, horizon_start_month: str) -> str:
    """`MPS-{horizon_start_month, no dash}-{MMDDHH}` -- mirrors
    `freeze_outlook`'s `FCV-{anchor_month, no dash}-{MMDDHH}`
    (app/services/demand_series.py) so a run and the outlook it was
    generated from read the same way and line up visually. `MMDDHH` drops
    the minute the previous `DDHHMM` shape had, so a same-plant-hour
    collision for the same horizon month is now the routine case (an
    ordinary session generating several runs inside one hour hits it every
    time), not an edge case -- collision handling lives in
    `app/services/numbering.next_timestamped_no`, serialized by this
    module's `_RUN_NO_LOCK_KEY`."""
    return await next_timestamped_no(
        db, lock_key=_RUN_NO_LOCK_KEY,
        column=MrpMpsRun.run_no,
        prefix=f"MPS-{horizon_start_month.replace('-', '')}-",
    )


def _compute_stats(lines: "list[WeeklyLine | MrpMpsLine]") -> dict:
    return {
        "line_count": len(lines),
        # `is_prebuild` = the line crossed into an earlier MONTH than the
        # demand's own bucket. Levelling inside the bucket is not counted
        # here (it would flag most of a healthy plan -- measured at 87% of
        # the lines of a gap-free plan; see mps_engine.WeeklyLine). Anything
        # asking "how early is this line" must read `weeks_early` instead.
        "prebuild_count": sum(1 for l in lines if l.is_prebuild),
        "capacity_gap_count": sum(1 for l in lines if l.capacity_gap),
        # Minimum lot size (mrp11): how much this plan makes over and above
        # the net requirement because batches were rounded up, and how much
        # of that the horizon never consumes -- stock the plant is left
        # holding when the plan runs out. Serialised as strings; Decimal
        # goes over the wire as a string everywhere in this codebase.
        "total_surplus": str(_tidy_total(l.surplus_qty for l in lines)),
        "unconsumed_surplus": str(_tidy_total(l.surplus_qty for l in lines)
                                  - _tidy_total(l.carry_in_qty for l in lines)),
    }


def _tidy_total(values) -> Decimal:
    return sum(values, Decimal("0"))


async def _no_shelf_life_stats(
    lines: "list[WeeklyLine | MrpMpsLine]", shelf_life: dict, token: str,
) -> list[dict]:
    """design §7: name the products this run planned with no shelf life on
    record. Unknown shelf life is not an error -- the engine still plans the
    product, it just refuses to pre-build it a single week (fail safe). That
    degradation is invisible from the outside: the plan simply looks
    capacity-tight. ERP's `exp` field has never been verified to be
    populated for finished goods (design §9 residual risk), so this makes
    the whole class of it visible on every run instead.

    Names come from mdm-api on the same degrade-to-`None` contract every
    other read here uses, and are only fetched when there IS something to
    name -- a fully-populated shelf-life map costs no extra call."""
    codes = sorted({l.material_code for l in lines
                    if shelf_life.get(l.material_code) is None})
    if not codes:
        return []
    names = await resolve_material_names(token)
    return [{"code": code, "name": names.get(code)} for code in codes]


async def _run_detail_response(db: SessionDep, run: MrpMpsRun) -> MpsRunDetailResponse:
    lines = await _load_lines(db, run.id)
    return MpsRunDetailResponse(
        id=run.id, run_no=run.run_no, forecast_version_id=run.forecast_version_id,
        horizon_start_month=run.horizon_start_month, horizon_months=run.horizon_months,
        status=run.status, safety_margin_fraction=run.safety_margin_fraction,
        generated_by=run.generated_by, stats=run.stats,
        production_lead_weeks=run.production_lead_weeks,
        week_calendar_mode=run.week_calendar_mode,
        week_start_dow=run.week_start_dow,
        frozen_months=run.frozen_months,
        frozen_until_month=_frozen_until(run),
        is_default=run.is_default,
        released_at=run.released_at,
        lines=_line_responses(run, lines),
    )


async def _build_demand_context(db: SessionDep, version: ForecastVersion) -> dict[str, dict[str, tuple[Decimal, Decimal]]]:
    """Re-derive the run's demand basis exactly as `_build_demand_items` did,
    but keep every month's gross forecast + rolled-forward opening stock
    (not just the positive-net-requirement ones), so `create_run` /
    `recalculate_run` can snapshot them onto each persisted line by
    (material_code, demand_month) at WRITE time (mrp07 migration --
    `MrpMpsLine.demand_forecast`/`opening_stock`). Reads (`get_run`, export)
    no longer call this; they read the stored columns straight off the line
    (see `_line_response`) so a released run's numbers stay frozen instead of
    drifting with live inventory. material -> {month: (forecast_qty,
    opening_stock)}."""
    months = _generate_months(version.horizon_start_month, version.horizon_months)
    by_material = await _load_forecast_by_material(db, version.id, months)

    ctx: dict[str, dict[str, tuple[Decimal, Decimal]]] = {}
    for material_code, forecast_cells in by_material.items():
        forecast_by_month = {m: forecast_cells.get(m, Decimal("0")) for m in months}
        breakdown = await get_opening_stock_breakdown(db, material_code)
        ctx[material_code] = {
            row.month: (row.forecast_qty, row.opening_stock)
            for row in compute_net_requirements(forecast_by_month, breakdown.opening_stock)
        }
    return ctx


def _carried_in(
    lines: list[MrpMpsLine], frozen_until: str | None,
) -> dict[uuid.UUID, Decimal]:
    """{line id: surplus on hand at the start of the line's demand month}.

    A product's surplus from one month is what later months draw on first, so
    the balance rolls forward: + `surplus_qty`, - `carry_in_qty` (the part a
    month used). Every line of a demand month gets the same figure, like
    `opening_stock`.

    Frozen lines are rolled on their own: they are copied from the plan in
    force, and the engine never offers their surplus to the months it plans."""
    groups: dict[tuple[str, bool], dict[str, list[MrpMpsLine]]] = {}
    for line in lines:
        key = (line.material_code, _in_frozen_zone(line, frozen_until))
        groups.setdefault(key, {}).setdefault(line.demand_month, []).append(line)

    on_hand: dict[uuid.UUID, Decimal] = {}
    for by_month in groups.values():
        balance = Decimal("0")
        for month in sorted(by_month):
            used = _tidy_total(l.carry_in_qty for l in by_month[month])
            # A frozen month can draw on a batch from before the copied lines.
            balance = max(balance, used)
            for line in by_month[month]:
                on_hand[line.id] = balance
            balance += _tidy_total(l.surplus_qty for l in by_month[month]) - used
    return on_hand


def _line_responses(run: MrpMpsRun, lines: list[MrpMpsLine]) -> list[MpsLineResponse]:
    """All lines of one run. Every read of a whole plan goes through here."""
    carried_in = _carried_in(lines, _frozen_until(run))
    return [
        _line_response(l, run.week_calendar_mode, run.week_start_dow)
        .model_copy(update={"carry_in_available_qty": carried_in[l.id]})
        for l in lines
    ]


def _line_response(line: MrpMpsLine, mode: str, start_dow: int) -> MpsLineResponse:
    """Reads the frozen demand-context snapshot straight off the line
    (`MrpMpsLine.demand_forecast`/`opening_stock`, written once at
    generate/recalculate time -- see `_build_demand_context`'s docstring).
    NULL (pre-mrp07 lines, never regenerated) defaults to 0 rather than a
    live recompute.

    `mode` is always the RUN's stored `week_calendar_mode`, never the
    current planning parameter -- it only labels `plan_week_start`, and a
    released plan whose column headings shifted under it because somebody
    edited a setting would be worse than no labels at all."""
    return MpsLineResponse(
        id=line.id, material_code=line.material_code, demand_month=line.demand_month,
        plan_week_start=line.plan_week_start, plan_week_month=line.plan_week_month,
        week_label=week_label(line.plan_week_start, mode, start_dow=start_dow),
        weeks_early=line.weeks_early,
        qty=line.qty, is_prebuild=line.is_prebuild,
        prebuild_reason=line.prebuild_reason, shelf_life_ok=line.shelf_life_ok,
        capacity_gap=line.capacity_gap, locked_by_planner=line.locked_by_planner,
        manual_adjusted=line.manual_adjusted, status=line.status,
        demand_forecast=line.demand_forecast if line.demand_forecast is not None else Decimal("0"),
        opening_stock=line.opening_stock if line.opening_stock is not None else Decimal("0"),
        lead_shortfall=line.lead_shortfall,
        surplus_qty=line.surplus_qty,
        carry_in_qty=line.carry_in_qty,
        carry_in_available_qty=line.carry_in_qty,
        covered_by_carry=line.covered_by_carry,
        late_production=line.late_production,
        surplus_expiry_risk=line.surplus_expiry_risk,
        below_min_lot=line.below_min_lot,
    )


def _compute_week_grid(
    run: MrpMpsRun, lines: list[MrpMpsLine], mode: str, start_dow: int,
) -> list[WeekGridEntry]:
    """Every week column this run's matrix (frontend) and xlsx export should
    show — mirrors `app/services/mps_export.py::build_mps_matrix_workbook`'s
    own `week_grid` construction EXACTLY (same union of the run's declared
    horizon and every month a line actually landed in, same contiguous
    month span so no month between them is skipped, same `weeks_of_month`
    walk) so the on-screen matrix and the exported sheet can never disagree
    on how many columns a run has.

    Duplicated here rather than imported from `mps_export.py`: that module
    is a services module and this is the api layer, the same
    layering `mps_export.py`'s own `_generate_months`/`_month_span`
    docstrings explain for why THEY duplicate rather than import from
    `mps_engine.py`/`net_requirement.py`.

    A week with zero lines still gets an entry — a maintenance week
    (`max_output_qty=0`) has zero lines BY CONSTRUCTION, and a consumer that
    derived "which weeks exist" from `lines` alone would give that week no
    column at all, and so no header to click to un-mark it. Both the
    Production Plan matrix and Task 10's WeekDrawer must build their
    columns from THIS list, never from `lines`."""
    horizon_months = _generate_months(run.horizon_start_month, run.horizon_months)
    touched_months = {line.plan_week_month for line in lines}
    all_months = set(horizon_months) | touched_months
    span_months = _month_span(min(all_months), max(all_months)) if all_months else []
    return [
        WeekGridEntry(week_start=w, week_month=month,
                      label=week_label(w, mode, start_dow=start_dow))
        for month in span_months for w in weeks_of_month(month, mode, start_dow=start_dow)
    ]


async def _compute_capacity_occupancy(
    db: SessionDep, lines: list[MrpMpsLine], mode: str, start_dow: int,
) -> list[CapacityOccupancyWeek]:
    """Used qty/SKU count per PLAN WEEK vs. the limits effective for that
    week (standing rules plus that week's exceptions), re-resolved fresh on
    every read, never stored.

    `capacity_gap` lines are excluded before anything is counted: they
    represent an un-placed shortfall, not a booked production slot, and
    consume no week's ledger (mps_engine.py's docstring). Counting them
    would report a maintenance week as over capacity purely because the
    demand it could not host is pinned there."""
    by_week: dict = {}
    for line in lines:
        if line.capacity_gap:
            continue
        skus, qty = by_week.get(line.plan_week_start, (set(), Decimal("0")))
        skus.add(line.material_code)
        by_week[line.plan_week_start] = (skus, qty + line.qty)

    occupancy: list[CapacityOccupancyWeek] = []
    for week in sorted(by_week):
        skus, qty = by_week[week]
        limits = await resolve_limits_for_week(db, week)
        occupancy.append(CapacityOccupancyWeek(
            week_start=week, week_month=owning_month(week, mode, start_dow=start_dow),
            week_label=week_label(week, mode, start_dow=start_dow),
            used_sku_count=len(skus), used_qty=qty,
            max_sku_count=limits.max_sku_count, max_output_qty=limits.max_output_qty,
        ))
    return occupancy


# ── Endpoints ────────────────────────────────────────────────────────────


@router.post("/runs", response_model=MpsRunDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_run(body: MpsRunCreate, db: SessionDep, payload: RunDep, token: BearerToken):
    version = await _get_version_or_404(db, body.forecast_version_id)
    if version.status != "confirmed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"forecast version {version.id} is '{version.status}', not 'confirmed' — "
                   "MPS can only be generated from a confirmed forecast",
        )

    safety_margin = body.safety_margin_fraction
    if safety_margin is None:
        safety_margin = DEFAULT_SAFETY_MARGIN_FRACTION
    lead = (body.production_lead_weeks if body.production_lead_weeks is not None
            else DEFAULT_PRODUCTION_LEAD_WEEKS)
    # The ONE place the current planning parameter is read. Everything
    # afterwards -- this request included -- goes through `run.week_calendar_mode`.
    mode = await _resolve_week_mode(db)
    start_dow = await _resolve_week_start_dow(db)
    today = plant_today()
    current_week = week_start_of(today, mode, start_dow=start_dow)

    # ── Frozen zone ────────────────────────────────────────────────────
    # The first `frozen_months` months (this one included) have had their
    # materials bought already, so their plan is inherited from the run
    # currently in force and is not re-planned.
    #
    # It is implemented by moving the engine's own floor: `current_week`
    # becomes the first week of the first LIQUID month, and the inherited
    # lines go in as `locked`. The engine already refuses to place anything
    # before `current_week` and already subtracts locked quantity from the
    # demand it re-plans, so the frozen weeks are structurally unreachable
    # rather than merely defended by a check somebody could forget. Demand
    # for a frozen month that the inherited plan does NOT cover is clamped
    # to the first liquid week and comes back flagged `lead_shortfall` --
    # "this should already have been started", which is exactly what it is.
    frozen_months = await _resolve_frozen_months(db)
    frozen_until = (_shift_month(today.strftime("%Y-%m"), frozen_months - 1)
                    if frozen_months else None)
    frozen_weekly: list[WeeklyLine] = []
    frozen_context: dict = {}
    # The plan in force -- not "the most recently released run". Switching
    # the active version back to an earlier one of the same group is meant
    # to change what the next plan inherits; reading the newest release
    # instead would quietly ignore the switch.
    live = await _default_run(db) if frozen_until is not None else None
    if live is None:
        # Nothing is in force yet, so nothing has been bought against a
        # plan: the first run plans its whole horizon, frozen zone included.
        # Freezing here would block production in the near months for no
        # reason and hand the planner a plan that starts three months out.
        frozen_until = None
    if frozen_until is not None:
        for l in await _load_lines(db, live.id):
            if not _in_frozen_zone(l, frozen_until):
                continue
            frozen_weekly.append(_frozen_weekly_line(l))
            frozen_context[(l.material_code, l.demand_month, l.plan_week_start)] = (
                l.locked_by_planner, l.manual_adjusted)
        current_week = _first_plannable_week(current_week, frozen_until, mode, start_dow)

    intent_lines = await _load_intent_lines(db, version)
    intent_codes = frozenset(l.material_code for l in intent_lines)

    demands = await _build_demand_items(db, version, intent_codes)
    limits_for_week = await _week_limits_lookup(db, _planning_weeks(
        current_week, _generate_months(version.horizon_start_month, version.horizon_months),
        mode, start_dow,
    ))
    shelf_life = await resolve_shelf_life(token)
    # Resolved from the CURRENT rules, like capacity itself: a recalculation
    # is meant to reflect today's plant, and only the calendar and lead time
    # are snapshots.
    min_lots = await resolve_min_lots(db, current_week)
    lines = generate_mps(
        demands, limits_for_week, shelf_life, safety_margin,
        lead_weeks=lead, current_week=current_week, mode=mode, start_dow=start_dow,
        min_lots=min_lots, locked=frozen_weekly or None,
        last_month=_last_month(version),
    )
    # Snapshot the demand context (gross forecast + rolled-forward opening
    # stock) onto each line NOW, at generate time -- see
    # `_build_demand_context`'s docstring for why reads no longer recompute
    # this from live inventory.
    ctx = await _build_demand_context(db, version)

    stats = _compute_stats(lines)
    stats["skipped_intent"] = _skipped_intent_stats(intent_lines)
    stats["no_shelf_life"] = await _no_shelf_life_stats(lines, shelf_life, token)

    run_no = await _next_run_no(db, version.horizon_start_month)
    run = MrpMpsRun(
        run_no=run_no,
        forecast_version_id=version.id,
        horizon_start_month=version.horizon_start_month,
        horizon_months=version.horizon_months,
        status="draft",
        safety_margin_fraction=safety_margin,
        generated_by=_sub_to_uuid(payload),
        stats=stats,
        production_lead_weeks=lead,
        week_calendar_mode=mode,
        week_start_dow=start_dow,
        # What was actually applied, not what the setting says: a first run
        # has nothing in force to inherit, so nothing is frozen and the
        # planner must be able to adjust those weeks.
        frozen_months=frozen_months if frozen_until is not None else 0,
    )
    db.add(run)
    await db.flush()  # assign run.id for the lines' FK below

    for line in lines:
        demand_forecast, opening_stock = ctx.get(line.material_code, {}).get(
            line.demand_month, (Decimal("0"), Decimal("0"))
        )
        db.add(MrpMpsLine(
            run_id=run.id, material_code=line.material_code, demand_month=line.demand_month,
            # plan_week_month comes from the engine, which computed it under
            # `mode`; recomputing it here would be a second implementation of
            # week ownership free to disagree with the one that placed the line.
            plan_week_start=line.plan_week_start, plan_week_month=line.plan_week_month,
            weeks_early=line.weeks_early,
            qty=line.qty, is_prebuild=line.is_prebuild,
            prebuild_reason=line.prebuild_reason, shelf_life_ok=line.shelf_life_ok,
            capacity_gap=line.capacity_gap, locked_by_planner=False, manual_adjusted=False,
            demand_forecast=demand_forecast, opening_stock=opening_stock,
            lead_shortfall=line.lead_shortfall,
            surplus_qty=line.surplus_qty, carry_in_qty=line.carry_in_qty,
            covered_by_carry=line.covered_by_carry,
            late_production=line.late_production,
            surplus_expiry_risk=line.surplus_expiry_risk,
            below_min_lot=line.below_min_lot,
        ))

    # An inherited frozen line keeps the planner flags it was released with:
    # it is the SAME committed production, not a fresh proposal, and losing
    # a planner's lock on it would let the next recalculate move it.
    if frozen_context:
        for row in (await _load_lines(db, run.id)):
            flags = frozen_context.get(
                (row.material_code, row.demand_month, row.plan_week_start))
            if flags is not None:
                row.locked_by_planner, row.manual_adjusted = flags

    await db.commit()
    await db.refresh(run)
    return await _run_detail_response(db, run)


@router.get("/runs", response_model=list[MpsRunSummaryResponse])
async def list_runs(db: SessionDep, _: ReportDep):
    """Every plan run, newest horizon group first and newest version first
    within a group.

    **Declared before `/runs/{run_id}`**: FastAPI matches routes in
    declaration order, so the parameterised route would otherwise swallow
    the literal path and try to parse "runs" as a UUID.

    Ordered by `COALESCE(released_at, created_at)` so an unreleased draft
    sorts by when it was generated -- a draft with a NULL release time must
    not sink to the bottom of its own group, which is where the planner
    looks for the work in progress.
    """
    rows = (await db.execute(
        select(MrpMpsRun).order_by(
            MrpMpsRun.horizon_start_month.desc(),
            sa_func.coalesce(MrpMpsRun.released_at, MrpMpsRun.created_at).desc(),
        )
    )).scalars().all()
    return rows


@router.post("/runs/{run_id}/set-default", response_model=MpsRunGetResponse)
async def set_default_run(run_id: uuid.UUID, db: SessionDep, _: ConfirmDep):
    """Make an already-released run of the CURRENT group the plan in force.

    Switching replays that run's stored lines -- it does not recalculate, so
    a plan switched back to is exactly the plan that was released, even if
    the forecast and the capacity rules have moved since.

    Two refusals, both 422:
    - a draft is not switchable (nothing was ever published from it);
    - a run from an older horizon group is not switchable, because that
      group's 18-month window is missing the newest month of demand and
      making it live would leave a month of materials unbought.
    """
    run = await _get_run_or_404(db, run_id)
    if run.is_default:
        return await _run_get_response(db, run)

    if run.status not in ("released", "superseded"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"run {run.run_no} is '{run.status}'; only a released plan can be "
                   f"made active. Release it instead.",
        )

    current = await _default_run(db)
    if current is not None and run.horizon_start_month != current.horizon_start_month:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"plan {run.run_no} covers {run.horizon_start_month}, and the plan in "
                f"force covers {current.horizon_start_month}; the plan group only "
                f"moves forward. Versions can be switched within a group, never "
                f"across one."
            ),
        )

    await _make_default(db, run)
    await db.commit()
    await db.refresh(run)
    return await _run_get_response(db, run)


@router.get("/runs/{run_id}/diff", response_model=MpsRunDiffResponse)
async def diff_run(
    run_id: uuid.UUID, db: SessionDep, _: ReportDep,
    against: uuid.UUID | None = Query(default=None),
):
    """What changed between this plan and another version of it.

    `against` defaults to the previous version of the same horizon group.
    A run with nothing before it answers with `baseline_run_id: null` and no
    cells -- the first version of a group genuinely has nothing to compare
    against, and that is not an error to show a planner.

    Read-only: nothing here writes, so comparing across groups is allowed
    even though *switching* across groups is not.
    """
    run = await _get_run_or_404(db, run_id)

    baseline_kind: str | None = None
    if against is None:
        baseline, baseline_kind = await _diff_baseline(db, run)
    else:
        baseline = await db.get(MrpMpsRun, against)
        if baseline is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                                detail="baseline run not found")
        baseline_kind = "explicit"

    if baseline is None:
        # Nothing to compare against. Diffing against an empty plan would
        # light up every cell as "new" and drown the one thing this view
        # exists for; a first version simply has no previous version.
        cells, summary = [], {"products_changed": 0, "weeks_changed": 0,
                              "total_delta": Decimal("0")}
    else:
        cells, summary = diff_cells(
            await _load_lines(db, run.id),
            await _load_lines(db, baseline.id),
        )
    return MpsRunDiffResponse(
        run_id=run.id,
        baseline_run_id=baseline.id if baseline else None,
        baseline_run_no=baseline.run_no if baseline else None,
        baseline_kind=baseline_kind,
        cells=[MpsDiffCell(**cell) for cell in cells],
        summary=MpsDiffSummary(**summary),
    )


@router.get("/runs/{run_id}", response_model=MpsRunGetResponse)
async def get_run(run_id: uuid.UUID, db: SessionDep, _: ReportDep):
    run = await _get_run_or_404(db, run_id)
    return await _run_get_response(db, run)


async def _run_get_response(db: SessionDep, run: MrpMpsRun) -> "MpsRunGetResponse":
    """The full run payload (lines + occupancy + week grid).

    Shared by `GET /runs/{id}` and `set-default`: after switching the plan in
    force the caller wants to look at the version it just activated, and
    handing back a different shape than the one the page already renders
    would mean the frontend needs two code paths for the same object."""
    lines = await _load_lines(db, run.id)
    # The run's OWN mode, never the current parameter (module docstring).
    mode = run.week_calendar_mode
    start_dow = run.week_start_dow
    occupancy = await _compute_capacity_occupancy(db, lines, mode, start_dow)
    week_grid = _compute_week_grid(run, lines, mode, start_dow)
    return MpsRunGetResponse(
        id=run.id, run_no=run.run_no, forecast_version_id=run.forecast_version_id,
        horizon_start_month=run.horizon_start_month, horizon_months=run.horizon_months,
        status=run.status, safety_margin_fraction=run.safety_margin_fraction,
        generated_by=run.generated_by, stats=run.stats,
        production_lead_weeks=run.production_lead_weeks,
        week_calendar_mode=mode,
        week_start_dow=start_dow,
        frozen_months=run.frozen_months,
        frozen_until_month=_frozen_until(run),
        is_default=run.is_default,
        released_at=run.released_at,
        lines=_line_responses(run, lines),
        capacity_occupancy=occupancy,
        week_grid=week_grid,
    )


@router.get("/runs/{run_id}/export")
async def export_run(
    run_id: uuid.UUID, db: SessionDep, _: ReportDep, token: BearerToken,
    unit: str = Query(default="t", pattern="^(kg|t)$"),
):
    """Production plan matrix as xlsx — mirrors forecast.py's `GET .../export`
    (openpyxl workbook built off the same per-line demand context `GET
    /runs/{id}` renders, returned as a binary attachment).

    Columns are WEEKS (`plan_week_start`) grouped under a merged month
    header row, and each product gets FOUR metric rows — Demand, Available,
    Planned, Gap. Demand and Available are month-grain: one merged, centred
    cell spanning that month's week columns, matching what
    `ProductionMatrix.tsx` renders for the same run. Only Planned and Gap
    are per week. See app/services/mps_export.py's docstring for the
    aggregation, the column derivation and the dedup rule.

    Names resolved the same one-batched-call/degrade-to-code contract every
    other mdm-api-backed read in this service uses (see
    resolve_material_names' docstring) — mdm-api trouble means every product
    row falls back to its bare material_code, never a broken export."""
    run = await _get_run_or_404(db, run_id)
    lines = await _load_lines(db, run.id)
    line_responses = _line_responses(run, lines)

    codes = {l.material_code for l in line_responses}
    names = await resolve_material_names(token) if codes else {}

    content = mps_export.build_mps_matrix_workbook(run, line_responses, unit, names)
    filename = f"production-plan-{run.run_no}.xlsx"
    return Response(
        content=content,
        media_type=_XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/runs/{run_id}/recalculate", response_model=MpsRunDetailResponse)
async def recalculate_run(run_id: uuid.UUID, db: SessionDep, payload: RunDep, token: BearerToken):
    run = await _get_run_or_404(db, run_id)
    _require_not_released(run)
    version = await _get_version_or_404(db, run.forecast_version_id)

    # The run's OWN calendar and lead, never the current planning parameter
    # or a fresh default -- see this module's docstring.
    mode = run.week_calendar_mode
    start_dow = run.week_start_dow
    lead = run.production_lead_weeks
    # Frozen months stay exactly as they are and planning starts after them,
    # the same way create_run does it (ISS-0367, FR-MPS-09). The zone is the
    # run's own, so a changed setting or the passing of time cannot thaw it.
    frozen_until = _frozen_until(run)
    current_week = _first_plannable_week(
        week_start_of(plant_today(), mode, start_dow=start_dow),
        frozen_until, mode, start_dow)

    existing_lines = await _load_lines(db, run.id)
    frozen_rows = [l for l in existing_lines if _in_frozen_zone(l, frozen_until)]
    frozen_ids = {l.id for l in frozen_rows}
    locked_existing = [l for l in existing_lines
                       if l.locked_by_planner and l.id not in frozen_ids]
    # Rebuilt byte for byte, `weeks_early`/`is_prebuild`/`lead_shortfall`
    # included: `generate_mps` echoes a locked line unchanged, so whatever
    # is put in here is exactly what comes back out and gets re-persisted.
    # (`capacity_gap` is never among them -- `update_line` refuses to lock a
    # gap row; see the module docstring. It is still passed through rather
    # than filtered here, so that a gap row locked by some other route would
    # hit the engine's own drop rule instead of being silently laundered.)
    locked_weekly = [
        WeeklyLine(
            material_code=l.material_code, demand_month=l.demand_month,
            plan_week_start=l.plan_week_start, plan_week_month=l.plan_week_month,
            qty=l.qty, is_prebuild=l.is_prebuild, weeks_early=l.weeks_early,
            prebuild_reason=l.prebuild_reason, shelf_life_ok=l.shelf_life_ok,
            capacity_gap=l.capacity_gap, locked=True, lead_shortfall=l.lead_shortfall,
        )
        for l in locked_existing
    ]
    # Two things `WeeklyLine` has no field for and the engine therefore
    # cannot carry: the planner-facing `manual_adjusted` flag, and the
    # already-frozen demand-context snapshot (a point-in-time value from
    # whenever the line was last generated -- NOT something to recompute
    # here, see `_build_demand_context`). Keyed on the FULL slot identity
    # `(material_code, demand_month, plan_week_start)`: weekly, one
    # (material, demand month) pair spans several lines, so the monthly
    # two-part key would copy one line's flags onto a different line.
    locked_manual_adjusted: dict = {}
    locked_demand_context: dict = {}
    for l in locked_existing:
        key = (l.material_code, l.demand_month, l.plan_week_start)
        # OR, not overwrite: two locked rows can share a slot only if a
        # planner moved one onto another, and `_merge_same_slot` will fold
        # them into one output line. A hand-edit on either row must survive.
        locked_manual_adjusted[key] = locked_manual_adjusted.get(key, False) or l.manual_adjusted
        locked_demand_context.setdefault(key, (l.demand_forecast, l.opening_stock))

    intent_lines = await _load_intent_lines(db, version)
    intent_codes = frozenset(l.material_code for l in intent_lines)

    # Same intent exclusion as create_run -- without it, a run generated
    # after intent rows were already skipped would silently re-admit them on
    # the very next recalculate.
    #
    # Demand is NOT filtered by the locked lines' keys. `generate_mps`
    # subtracts each locked quantity from its own (material, demand month)
    # demand BY WEEK and re-plans the remainder; dropping the whole key here
    # -- what the month-based version did -- would delete the part of that
    # month's demand the planner did not lock.
    demands = await _build_demand_items(db, version, intent_codes)
    limits_for_week = await _week_limits_lookup(db, _planning_weeks(
        current_week, _generate_months(version.horizon_start_month, version.horizon_months),
        mode, start_dow,
    ))
    shelf_life = await resolve_shelf_life(token)
    min_lots = await resolve_min_lots(db, current_week)
    lines = generate_mps(
        demands, limits_for_week, shelf_life, run.safety_margin_fraction,
        lead_weeks=lead, current_week=current_week, mode=mode, start_dow=start_dow,
        locked=[_frozen_weekly_line(l) for l in frozen_rows] + locked_weekly,
        min_lots=min_lots, last_month=_last_month(version),
    )
    # The engine echoes the frozen lines back; their rows never left the table.
    lines = [l for l in lines if not (l.locked and _in_frozen_zone(l, frozen_until))]
    # Snapshot the demand context for the newly (re)placed, non-locked lines
    # -- same write-time contract as create_run.
    ctx = await _build_demand_context(db, version)

    await db.execute(delete(MrpMpsLine).where(
        MrpMpsLine.run_id == run.id, MrpMpsLine.id.not_in(frozen_ids)))
    for line in lines:
        key = (line.material_code, line.demand_month, line.plan_week_start)
        if line.locked:
            manual_adjusted = locked_manual_adjusted.get(key, False)
            # Carried over unchanged -- don't null a locked line's already-
            # stored context just because it was re-persisted this cycle.
            demand_forecast, opening_stock = locked_demand_context.get(
                key, (Decimal("0"), Decimal("0"))
            )
        else:
            manual_adjusted = False
            demand_forecast, opening_stock = ctx.get(line.material_code, {}).get(
                line.demand_month, (Decimal("0"), Decimal("0"))
            )
        db.add(MrpMpsLine(
            run_id=run.id, material_code=line.material_code, demand_month=line.demand_month,
            plan_week_start=line.plan_week_start, plan_week_month=line.plan_week_month,
            weeks_early=line.weeks_early,
            qty=line.qty, is_prebuild=line.is_prebuild,
            prebuild_reason=line.prebuild_reason, shelf_life_ok=line.shelf_life_ok,
            capacity_gap=line.capacity_gap, locked_by_planner=line.locked,
            manual_adjusted=manual_adjusted,
            demand_forecast=demand_forecast, opening_stock=opening_stock,
            lead_shortfall=line.lead_shortfall,
            surplus_qty=line.surplus_qty, carry_in_qty=line.carry_in_qty,
            covered_by_carry=line.covered_by_carry,
            late_production=line.late_production,
            surplus_expiry_risk=line.surplus_expiry_risk,
            below_min_lot=line.below_min_lot,
        ))
    whole_plan = [*frozen_rows, *lines]
    stats = _compute_stats(whole_plan)
    stats["skipped_intent"] = _skipped_intent_stats(intent_lines)
    stats["no_shelf_life"] = await _no_shelf_life_stats(whole_plan, shelf_life, token)
    run.stats = stats

    await db.commit()
    await db.refresh(run)
    return await _run_detail_response(db, run)


@router.patch("/runs/{run_id}/lines/{line_id}", response_model=MpsLineResponse)
async def update_line(
    run_id: uuid.UUID, line_id: uuid.UUID, body: MpsLineUpdate,
    db: SessionDep, _: RunDep, token: BearerToken,
):
    """Hand-adjust one line: change its quantity, move it to a different
    WEEK, or lock it (design §5.2's adjust drawer).

    Moving a line is not a relabelling. `plan_week_month` is recomputed from
    the new week under the RUN's own `week_calendar_mode` (the same
    ownership rule the engine placed the line with), `weeks_early` is
    recomputed against the demand month's lead-shifted target week, and the
    move is put through **the engine's own shelf-life rule**
    (`_placement_allowed`) -- imported rather than restated, because that
    function is deliberately the single consumption point of the rule and a
    second copy here would be free to drift from it.

    `prebuild_reason` moves with the line too (it explains an event that has
    just been superseded) -- rewritten for a cross-month move, cleared for a
    move inside the bucket, and left alone on a `capacity_gap` line, whose
    reason is about unmet demand rather than about a week.

    A move the shelf-life rule refuses is REJECTED (422), not stored with
    `shelf_life_ok=False`. The engine only ever puts that flag on a
    `capacity_gap` line -- a produced line always carries
    `shelf_life_ok=True` -- so storing a produced line that fails the rule
    would invent a row shape nothing downstream knows how to read, for
    product that expires before the month it was made for.

    A move into a week BEFORE the current one is rejected the same way, and
    for a structurally similar reason: the engine's canvas is `w >= current`
    in every bucket, so a line parked in a past week is counted against its
    demand (`held_by_demand`) while occupying no week of the capacity
    ledger. The plan would then show demand as satisfied by production the
    factory has no room booked for. `AdjustDrawer`'s week picker filters
    past weeks out for the same reason; this is the enforcement behind it.
    """
    run = await _get_run_or_404(db, run_id)
    _require_not_released(run)
    line = await _get_line_or_404(db, run_id, line_id)
    mode = run.week_calendar_mode
    start_dow = run.week_start_dow

    # The frozen zone is not a UI convention: its materials are already
    # bought, so the API refuses to change it whatever the caller is. A
    # greyed-out cell stops a click, not a request.
    frozen_until = _frozen_until(run)
    if frozen_until is not None and line.plan_week_month <= frozen_until:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"the week of {line.plan_week_start.isoformat()} is inside this run's "
                f"frozen zone (through {frozen_until}); its materials are already "
                f"purchased and the plan cannot be changed"
            ),
        )

    changed = False
    if body.qty is not None and body.qty != line.qty:
        line.qty = body.qty
        changed = True
    if body.plan_week_start is not None and body.plan_week_start != line.plan_week_start:
        week = body.plan_week_start
        if week_start_of(week, mode, start_dow=start_dow) != week:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"{week.isoformat()} is not the start of a week under this run's "
                       f"'{mode}' calendar",
            )
        current_week = week_start_of(plant_today(), mode,
                                     start_dow=start_dow)
        if week < current_week:
            # A past week is not a place production can happen, and the
            # engine's canvas says so: every bucket is `[w for w in
            # weeks_of_month(...) if w >= current]`. A locked line sitting
            # in a week the canvas does not contain is seeded into
            # `held_by_demand` (so it CONSUMES its demand) but into no
            # week's capacity ledger (so it consumes no capacity) -- the
            # quantity disappears from the factory's load while still
            # counting as satisfied demand. Rejected here rather than
            # stored, for the same reason a shelf-life-illegal move is:
            # a row the engine cannot represent must not reach the table.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"the week of {week.isoformat()} has already passed (the current week "
                       f"starts {current_week.isoformat()}); production cannot be planned into "
                       "a past week -- it would consume the demand without occupying any "
                       "week's capacity",
            )
        target = _target_week(line.demand_month, run.production_lead_weeks, current_week,
                              mode, start_dow)
        weeks_early = _weeks_between(week, target, mode, start_dow)
        shelf_life = await resolve_shelf_life(token)
        if not _placement_allowed(
            week, line.demand_month, shelf_life.get(line.material_code),
            run.safety_margin_fraction, weeks_early,
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"the week of {week.isoformat()} is {weeks_early} week(s) earlier than "
                       f"{line.material_code}'s target week for {line.demand_month} demand, "
                       "which its shelf life does not allow",
            )
        moved_from = line.plan_week_start
        line.plan_week_start = week
        line.plan_week_month = owning_month(week, mode, start_dow=start_dow)
        line.weeks_early = weeks_early
        # Same definition the engine uses: a pre-build is production pulled
        # into an earlier MONTH than the demand's own bucket. Moving within
        # the bucket is levelling, however early in it the new week sits.
        line.is_prebuild = line.plan_week_month < owning_month(target, mode,
                                                              start_dow=start_dow)
        if not line.capacity_gap:
            # `prebuild_reason` explains an EVENT, so it has to move with the
            # line. Left alone, a hand-move either produced `is_prebuild=True`
            # with no reason at all, or kept the engine's narrative about a
            # week the line is no longer in. Mirrors `_early_note`'s wording
            # for a cross-month move and the engine's "levelling has nothing
            # to explain" for one inside the bucket.
            #
            # A `capacity_gap` line keeps its reason: that text explains why
            # the quantity is UNMET, which moving the row does not change.
            if line.is_prebuild:
                plural = "" if weeks_early == 1 else "s"
                line.prebuild_reason = (
                    f"pre-built {weeks_early} week{plural} early: moved by hand from the "
                    f"week of {moved_from.isoformat()}"
                )
            else:
                line.prebuild_reason = None
        changed = True
    if body.locked_by_planner is not None:
        if body.locked_by_planner and line.capacity_gap:
            # See the module docstring: the engine drops locked gap lines,
            # so allowing this would silently clear the lock (and this row's
            # manual_adjusted and demand-context snapshot) on the next
            # recalculate. Refusing is the only outcome a planner can see.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="a capacity_gap line is unmet demand, not committed production, and "
                       "cannot be locked -- resolve the gap (add capacity, or move/adjust the "
                       "line) and lock the resulting production line instead",
            )
        line.locked_by_planner = body.locked_by_planner
    if changed:
        line.manual_adjusted = True

    await db.commit()
    await db.refresh(line)
    return _line_response(line, mode, start_dow)


async def publish_demands_from_run(db: SessionDep, run: MrpMpsRun) -> None:
    """Make `run` the demand set 1C purchases against.

    **The one implementation.** Both releasing a run and switching the plan
    in force need exactly this, and a second copy that drifts from the first
    means either double-counted demand or materials nobody buys -- the class
    of silent failure this module keeps having to defend against. Does not
    commit; the caller owns the transaction.

    Deletes EVERY prior `demand_type='mps'` row, system-wide -- not scoped
    to this run's `forecast_version_id`. Multiple forecast versions can be
    confirmed at once, but only one MPS lineage is ever live (design §8);
    scoping the delete would leave a prior release's rows behind forever
    whenever it was built off a different version_id, and silently
    double-count demand.
    """
    await db.execute(delete(MrpDemand).where(MrpDemand.demand_type == "mps"))

    for line in await _load_lines(db, run.id):
        if line.capacity_gap:
            # Unmet-demand exception, not a booked production order -- never
            # materialized into mrp_demands (see module docstring). Still
            # persisted as an MrpMpsLine, so it stays visible.
            continue
        if line.qty <= 0:
            # A month covered in full by an earlier batch's surplus. It
            # exists so the matrix can show the month; there is nothing to
            # produce, so there is nothing for 1C to buy materials for.
            continue
        db.add(MrpDemand(
            source_run_id=run.id, demand_type="mps", material_code=line.material_code,
            # demand_month here means "the month production is booked in",
            # which weekly is the plan week's owning month -- the same
            # substitution the monthly version made with plan_month.
            demand_month=line.plan_week_month, plan_week_start=line.plan_week_start,
            qty=line.qty,
        ))


def diff_cells(current, baseline) -> tuple[list[dict], dict]:
    """Per-cell planned-quantity differences between two runs' lines.

    Pure function, no DB. A "cell" is `(material_code, plan_week_start)` --
    **the matrix cell the planner is looking at**. Diffing at demand-month
    grain instead would produce differences that cannot be drawn on the grid
    they are meant to annotate. Several lines routinely share a cell (a
    levelled run serving two demand months), so quantities are summed before
    comparing.

    `capacity_gap` lines are excluded: a gap is unmet demand, not production.
    Counting it would report a quantity that was never made as a decrease.

    Cells present on only ONE side are reported with the missing side as 0.
    The vanished ones matter most -- a product moved out of a week has no
    line in the new plan at all, so anything that iterates the new plan's
    rows alone would silently drop exactly the half a planner most needs to
    see.
    """
    def totals(lines) -> dict:
        out: dict[tuple, Decimal] = {}
        for line in lines:
            if line.capacity_gap:
                continue
            key = (line.material_code, line.plan_week_start)
            out[key] = out.get(key, Decimal("0")) + line.qty
        return out

    after_totals, before_totals = totals(current), totals(baseline)

    cells: list[dict] = []
    for key in sorted(set(after_totals) | set(before_totals)):
        before = before_totals.get(key, Decimal("0"))
        after = after_totals.get(key, Decimal("0"))
        if before == after:
            continue
        cells.append({
            "material_code": key[0], "plan_week_start": key[1],
            "before": before, "after": after, "delta": after - before,
        })

    summary = {
        "products_changed": len({c["material_code"] for c in cells}),
        "weeks_changed": len({c["plan_week_start"] for c in cells}),
        "total_delta": sum((c["delta"] for c in cells), Decimal("0")),
    }
    return cells, summary


async def _previous_version(db: SessionDep, run: MrpMpsRun) -> MrpMpsRun | None:
    """The version of `run`'s own group that comes immediately before it.

    Ordered exactly like `GET /runs` so "the previous version" means the row
    directly under this one in the picker -- two different answers to the
    same question would be worse than no default at all."""
    group = (await db.execute(
        select(MrpMpsRun)
        .where(MrpMpsRun.horizon_start_month == run.horizon_start_month)
        .order_by(sa_func.coalesce(MrpMpsRun.released_at, MrpMpsRun.created_at).desc(),
                  MrpMpsRun.run_no.desc())
    )).scalars().all()
    ids = [r.id for r in group]
    if run.id not in ids:
        return None
    position = ids.index(run.id)
    return group[position + 1] if position + 1 < len(group) else None


async def _diff_baseline(db: SessionDep, run: MrpMpsRun) -> tuple[MrpMpsRun | None, str | None]:
    """What `run` is compared against, and which KIND of baseline that is.

    **The plan in force**, unless `run` is itself the plan in force, in which
    case the version it replaced.

    The first rule tried was "the previous version in this run's own group",
    and a planner took one look and asked the question that killed it: with
    two versions where the newer one is active, selecting the older one gives
    it no previous version at all, and selecting the active one compares it
    against the other -- so "the previous version" means something different
    depending on which row you are standing on, and nothing at all on the
    oldest row. "Against what is live" is the same question from every row.

    The kind travels back with the baseline because the two answers deserve
    different sentences on screen: "against the live plan" and "against the
    version this one replaced" are not interchangeable.
    """
    active = await _default_run(db)
    if active is not None and active.id != run.id:
        return active, "active"
    previous = (await _replaced_plan(db, run) if active is not None
                else await _previous_version(db, run))
    return (previous, "previous") if previous is not None else (None, None)


async def _replaced_plan(db: SessionDep, active: MrpMpsRun) -> MrpMpsRun | None:
    """The plan that was in force before `active`, or None for the first one.

    Only released plans count: a draft was never in force (ISS-0396,
    FR-PLN-09). Among them it is the one written last, not the one released
    last -- a released run is frozen, so the only thing that still writes it
    is `_make_default` taking the marker away from it, and after a switch
    back the latest release is not the plan that was replaced."""
    return (await db.execute(
        select(MrpMpsRun)
        .where(MrpMpsRun.released_at.is_not(None), MrpMpsRun.id != active.id)
        .order_by(MrpMpsRun.updated_at.desc(), MrpMpsRun.released_at.desc())
        .limit(1)
    )).scalars().first()


async def _default_run(db: SessionDep) -> MrpMpsRun | None:
    """The plan currently in force, or None before anything is released."""
    return (await db.execute(
        select(MrpMpsRun).where(MrpMpsRun.is_default.is_(True))
    )).scalars().first()


async def _make_default(db: SessionDep, run: MrpMpsRun) -> None:
    """Move the in-force marker onto `run` and rewrite the live demand.

    The old marker is cleared and FLUSHED before the new one is set: the
    partial unique index allows exactly one `is_default` row, so setting the
    new one first would collide inside the transaction.

    Every run in an older horizon group is superseded here, drafts included.
    The plan group only moves forward, and a draft of an older group left
    alive is a draft somebody could release later to walk it backwards.

    The marker is cleared last, so that the replaced plan is the released run
    written most recently -- `_replaced_plan` reads that.
    """
    for older in (await db.execute(
        select(MrpMpsRun).where(
            MrpMpsRun.horizon_start_month < run.horizon_start_month,
            MrpMpsRun.status != "superseded",
        )
    )).scalars().all():
        older.status = "superseded"
    await db.flush()

    for other in (await db.execute(
        select(MrpMpsRun).where(MrpMpsRun.is_default.is_(True), MrpMpsRun.id != run.id)
    )).scalars().all():
        other.is_default = False
    await db.flush()

    run.is_default = True
    await publish_demands_from_run(db, run)


@router.post("/runs/{run_id}/confirm-release", response_model=MpsRunDetailResponse)
async def confirm_release(run_id: uuid.UUID, db: SessionDep, _: ConfirmDep):
    run = await _get_run_or_404(db, run_id)

    # Re-releasing the plan already in force is a no-op, not a 409: the
    # caller asked for a state the system is already in, and the alternative
    # (rejecting) makes a double-click look like a failure.
    if run.is_default:
        return await _run_detail_response(db, run)

    _require_not_released(run)

    current = await _default_run(db)
    if current is not None and run.horizon_start_month < current.horizon_start_month:
        # Releasing makes a run the plan in force, so releasing an older
        # group's draft would walk the in-force group BACKWARDS -- exactly
        # what "the group only moves forward" forbids. Without this check
        # that rule would only exist in the UI.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"this plan covers {run.horizon_start_month}, which is older than the "
                f"plan currently in force ({current.horizon_start_month}); the plan "
                f"group only moves forward. Generate a new plan from the current "
                f"horizon instead."
            ),
        )

    run.status = "released"
    run.released_at = datetime.now(timezone.utc)
    await _make_default(db, run)
    await db.commit()
    await db.refresh(run)
    return await _run_detail_response(db, run)
