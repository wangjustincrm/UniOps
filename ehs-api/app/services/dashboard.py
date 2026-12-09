"""The management dashboard HSE circulates, reproduced from live data.

They shared the spreadsheet version they send the management team each month and
asked for it to be replicated. This builds the same tiles and the same charts
off the records the module already holds.

Two panels on their sheet have no source here and are reported as such rather
than filled with something plausible:

* **JHSC meeting attendance** comes from the committee module. It reports
  "no meetings recorded" rather than a flat line when the year is empty — an
  empty chart and a committee that never met look identical otherwise.
* **RIR** needs hours worked. HSE enters one figure a month under Settings;
  where months are missing the rate is still shown, with a note saying which,
  because a short divisor makes the rate read *higher* than it is and nobody
  can tell by looking. With nothing entered at all it is null rather than
  zero — a zero injury rate reads like a good year rather than a missing
  divisor.

Everything else is real. The year is the calendar year in Ontario local time —
a report filed at 20:00 on 31 December belongs to that year, not to the next one
it already is in UTC. ★ That is now true: `_year_bounds` converts through
`day_bounds`, where before it handed Postgres two bare dates and got the UTC
year back.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import hours as hours_service
from app.services.day_range import day_bounds, plant_today
from app.services.reporting import per_base_hours

ONTARIO = ZoneInfo("America/Toronto")



def _year_bounds(year: int) -> tuple[datetime, datetime]:
    """The year, as the instants that bound it here.

    ★ It used to return two bare dates. Postgres compares a date against a
    timestamptz by reading the date in the session's timezone, and that session
    is UTC — so the year was the UTC year, and an injury at 8pm on 31 December
    was counted in the following one. The docstring at the top of this file
    claimed otherwise, which is how it survived: the comment described the
    intention and nobody checked it against the comparison.
    """
    return day_bounds(date(year, 1, 1), date(year, 12, 31))


# ★ UAT 22: which corrective actions the Annual Corrective Action Closure
# Rate counts — every one raised in the year but the cancelled ones.
CLOSURE_COUNTED = "status <> 'cancelled'"


async def headline(db: AsyncSession, *, year: int, hours_worked: float | None) -> dict:  # noqa: PLR0914
    """The five boxes along the top, and the rates and cost under them."""
    start, end = _year_bounds(year)

    row = (await db.execute(text("""
        select
          count(*)                                                  as incidents,
          count(*) filter (where injury_class is not null)          as injuries,
          count(*) filter (where injury_class = 'first_aid')        as first_aid,
          count(*) filter (where injury_class = 'medical_aid')      as medical,
          count(*) filter (where injury_class = 'lost_time')        as lost_time,
          count(*) filter (where injury_class in ('medical_aid','lost_time')
                              or mol_reportable)                    as recordable,
          count(*) filter (where injury_class in ('medical_aid','lost_time')) as dart,
          coalesce(sum(cost), 0)                                    as cost_total,
          count(*) filter (where cost is not null)                  as cost_known,
          coalesce(sum(lost_time_hours), 0)                         as lost_hours,
          coalesce(sum(lost_time_hours) filter (where cost is null), 0) as uncosted_hours,
          count(*) filter (where injury_class = 'lost_time'
                              and lost_time_hours is null)          as hours_not_entered
        from ehs_incidents
       where occurred_at >= :start and occurred_at < :end
         and status <> 'draft'
    """), {"start": start, "end": end})).one()

    (incidents, injuries, first_aid, medical, lost_time, recordable, dart,
     cost_total, cost_known, lost_hours, uncosted_hours, hours_not_entered) = row

    # ★ UAT 19 (SF-15): the Estimated Incident Cost, by HSE's confirmed math
    # (services/incident_cost.py) for every incident sent, once HSE's rates are
    # set under Rules. A cost entered on an incident itself still wins for that
    # incident — none can be entered from a screen today, but one that is there
    # is a fact and the estimate is not.
    from app.services import incident_cost
    rules = (await db.execute(text("select lost_time_rules from ehs_config where id = 1"))).scalar()
    r = incident_cost.rates(rules)
    cost_total = Decimal(str(cost_total or 0))
    if r is not None:
        uncosted = incidents - cost_known
        # ★ UAT 20 (c20-cost): the investigation only on an incident that was
        # investigated, at its own hours — summed here with the same function
        # the incident page uses, so the two cannot disagree.
        investigations = Decimal(0)
        for started, signed, entered, reopened in (await db.execute(text("""
            select investigation_started_at, investigation_signed_at, investigation_hours,
                   investigation_reopenings
              from ehs_incidents
             where occurred_at >= :start and occurred_at < :end
               and status <> 'draft' and cost is null
               and (investigation_signed_at is not null or investigation_hours is not null)
        """), {"start": start, "end": end})).all():
            investigations += incident_cost.investigation_cost(r, incident_cost.investigation_time(
                started=started, signed=signed, entered=entered, reopened=reopened))
        cost_total += (uncosted * incident_cost.office_cost(r) + investigations
                       + Decimal(str(uncosted_hours or 0)) * r["employee_wage"])
        cost_known = incidents

    # Days since the last injury, not since the last record of any kind.
    #
    # It counted everything — a near miss, a spill, a security matter — so
    # reporting a good catch reset the tile to zero, which punishes exactly the
    # behaviour the near-miss reporting is there to encourage. HSE asked for it
    # to mean medical incidents, and to be labelled that way. Same definition as
    # the count beside it: any injury class, drafts excluded, so an incident
    # re-classed as no injury stops counting in both. Days at the plant on both
    # ends; None when there has never been one, which the page says in words.
    last = (await db.execute(text(
        "select max(occurred_at) from ehs_incidents"
        " where injury_class is not null and status <> 'draft'"))).scalar()
    days_since = None
    if last is not None:
        days_since = (plant_today() - last.astimezone(ONTARIO).date()).days

    # An explicit figure wins — the reports let somebody try a what-if number —
    # but the stored monthly entries are the real source.
    entered = await hours_service.hours_for_year(db, year)
    hours = Decimal(str(hours_worked)) if hours_worked else entered.usable
    rir = per_base_hours(recordable, hours)

    # ★ UAT 22 (c22-other): "remove the DART rate and replace it with Annual
    # Corrective Action Closure Rate which is calculated by (corrective
    # Actions closed ÷ total corrective actions) × 100". The actions raised in
    # the year (created_at, plant time), cancelled ones left out — decided
    # against, so neither owed nor done; closed meaning closed today, as the
    # corrective actions chart counts closed. A cohort, so it can never pass
    # 100 %, and an action raised in December still counts against its year.
    capa_total, capa_closed = (await db.execute(text(f"""
        select count(*) filter (where {CLOSURE_COUNTED}),
               count(*) filter (where status = 'closed')
          from ehs_actions
         where created_at >= :start and created_at < :end
    """), {"start": start, "end": end})).one()

    return {
        "year": year,
        "incidents": incidents,
        "injuries": injuries,
        "first_aid": first_aid,
        "medical": medical,
        "lost_time": lost_time,
        "recordable": recordable,
        "rir": rir,
        # Moved here from Reports (round 9, "move the injury rate graph to the
        # dashboard near the top"), worked out by the same function.
        "lost_time_rate": per_base_hours(lost_time, hours),
        "dart_rate": per_base_hours(dart, hours),
        # ★ UAT 22: the counts behind the rates, for the math under Settings →
        # Rules. DART is no longer on the dashboard itself (c22-other).
        "dart": dart,
        "capa_total": capa_total or 0,
        "capa_closed": capa_closed or 0,
        "capa_closure_rate": (round(capa_closed * 100.0 / capa_total, 1) if capa_total else None),
        "days_since_last_incident": days_since,
        # Only what has been entered. `cost_known_count` of `incidents` carry a
        # cost at all; the page says so, so a partial sum is not read as the
        # whole cost. The formula that will fill this in is still with Kirk.
        "cost_total": float(cost_total or 0),
        # Averaged over incidents that have a cost, not over all of them: a
        # blank cost is unknown, not zero, and averaging over blanks understates
        # every incident that was actually costed.
        "cost_average": (round(float(cost_total) / cost_known, 2) if cost_known else None),
        "cost_known_count": cost_known,
        "lost_time_hours": float(lost_hours or 0),
        # ★ UAT 19: lost-time injuries whose hours HSE has not entered yet —
        # the hours, and the cost with them, are short by those.
        "lost_time_hours_missing": hours_not_entered,
        # What the cost still needs, in words; None once it is complete.
        "cost_note": (
            None if r is not None else
            "Set the wages, the office rate and the hours under Settings → Rules "
            "to estimate every incident's cost."),
        "hours_worked": float(hours) if hours else None,
        # Says which months are missing when some are, rather than presenting a
        # rate computed on a short divisor as though it were complete.
        "rir_note": None if hours_worked else entered.note(),
    }


async def medical_events_by_month(db: AsyncSession, *, year: int) -> list[dict]:
    """Their stacked column: first aid / medical / lost time, month by month."""
    start, end = _year_bounds(year)
    rows = (await db.execute(text("""
        select to_char(timezone('America/Toronto', occurred_at), 'MM') as m,
               injury_class,
               count(*)
          from ehs_incidents
         where occurred_at >= :start and occurred_at < :end
           and injury_class is not null
           and status <> 'draft'
      group by 1, 2
    """), {"start": start, "end": end})).all()

    # Every month present, including the empty ones — a gap in a bar chart reads
    # as "no data collected", a zero reads as "nothing happened".
    out = {f"{m:02d}": {"month": f"{m:02d}", "first_aid": 0, "medical_aid": 0, "lost_time": 0}
           for m in range(1, 13)}
    for m, cls, n in rows:
        if cls in out[m]:
            out[m][cls] = n
    return list(out.values())


async def near_misses_by_month(db: AsyncSession, *, year: int) -> list[dict]:
    """Near misses and good catches per month, this year against last.

    ★ Two years wide, and bounded the same way one year is. It used to pass two
    bare dates, which Postgres read in UTC while the months below are grouped in
    Ontario time — so the window and the grouping disagreed at both ends and the
    January and December bars were each short by whatever fell in the four hours
    between them.
    """
    start, end = day_bounds(date(year - 1, 1, 1), date(year, 12, 31))
    rows = (await db.execute(text("""
        select extract(year  from timezone('America/Toronto', occurred_at))::int as y,
               to_char(timezone('America/Toronto', occurred_at), 'MM')          as m,
               count(*)
          from ehs_incidents
         where form_kind = 'near_miss'
           and occurred_at >= :start and occurred_at < :end
           and status <> 'draft'
      group by 1, 2
    """), {"start": start, "end": end})).all()

    out = {f"{m:02d}": {"month": f"{m:02d}", "this_year": 0, "last_year": 0, "closed": 0}
           for m in range(1, 13)}
    for y, m, n in rows:
        out[m]["this_year" if y == year else "last_year"] = n
    # ★ UAT 22 (c22-other): "make the Near misses recorded graph look like the
    # Corrective actions raised and closed graph with 2 columns, 1 created
    # yellow bar, and 1 closed green bar for each month." Closed in the month,
    # as the corrective actions chart counts closed: by when it was closed
    # (the last close, if reopened), only those closed now.
    ys, ye = _year_bounds(year)
    for m, n in (await db.execute(text("""
        select to_char(timezone('America/Toronto', closed_at), 'MM'), count(*)
          from ehs_incidents
         where form_kind = 'near_miss' and status = 'closed'
           and closed_at >= :start and closed_at < :end
      group by 1
    """), {"start": ys, "end": ye})).all():
        out[m]["closed"] = n
    return list(out.values())


async def body_parts(db: AsyncSession, *, year: int) -> dict:
    """Which parts of the body were hurt: by entry, and by region of the figure.

    ★ Incidents, not injured people: `count(*)` over the persons table counted
    an incident twice when two people hurt the same part, and every other chart
    on this page counts incidents. It also has to agree with what opening the
    bar shows, or the reader counts the rows, gets a smaller number and stops
    believing both. The same holds for a region: an incident where one person
    hurt a hand and another a finger is one incident on the hand.

    `rows` keep the recorded wording, which is what the register opens on.
    `regions` shade the figure; `off_picture` are the counted rows the figure
    cannot show (body_map.py says why), so its total never silently falls
    short of the list's.
    """
    from app.services.body_map import region_for

    start, end = _year_bounds(year)
    found = (await db.execute(text("""
        select distinct i.id, p.body_part_label, v.code, v.attrs
          from ehs_incident_persons p
          join ehs_incidents i on i.id = p.incident_id
          left join ehs_vocabulary_items v on v.id = p.body_part_id
         where i.occurred_at >= :start and i.occurred_at < :end
           and p.body_part_label is not null
           and i.status <> 'draft'
    """), {"start": start, "end": end})).all()

    by_label: dict[str, set] = {}
    by_region: dict[str, set] = {}
    label_region: dict[str, str | None] = {}
    for incident_id, label, code, attrs in found:
        by_label.setdefault(label, set()).add(incident_id)
        region = region_for(code, attrs)
        # One wording, one place: the first entry seen decides, which only
        # matters if two entries share a label, and then they are one bar too.
        label_region.setdefault(label, region)
        if region:
            by_region.setdefault(region, set()).add(incident_id)

    rows = sorted(({"label": label, "count": len(ids), "region": label_region[label]}
                   for label, ids in by_label.items()),
                  key=lambda r: (-r["count"], r["label"]))
    return {
        "rows": rows,
        "regions": {k: len(v) for k, v in by_region.items()},
        "off_picture": [r for r in rows if r["region"] is None],
    }


async def injured_by_location(db: AsyncSession, *, year: int) -> list[dict]:
    """Where the injuries actually happened.

    ★ Round 4: "where it happened is part of the incident creation record, but
    that location is not accurate in the dashboard where people are getting hurt
    graph."

    It was not the location at all. The panel headed "Where people are getting
    hurt" was grouped by `department_id`, and an incident's department is the
    department of the person who was hurt — so somebody from Production injured
    in the warehouse counted towards Production, and the plant area the reporter
    chose on the form was not on the dashboard anywhere. Both are worth having;
    only one of them answers "where".

    Grouped on the live `locations` path rather than the snapshot on the
    incident, so renaming an area does not split its history into two bars.
    """
    start, end = _year_bounds(year)
    rows = (await db.execute(text("""
        select i.location_id, coalesce(l.path, 'Not recorded'), count(*)
          from ehs_incidents i
          left join locations l on l.id = i.location_id
         where i.occurred_at >= :start and i.occurred_at < :end
           and i.injury_class is not null
           and i.status <> 'draft'
      group by 1, 2
      order by count(*) desc, 2
    """), {"start": start, "end": end})).all()
    return [{"id": str(loc_id) if loc_id else None, "label": label, "count": n}
            for loc_id, label, n in rows]


async def injured_by_department(db: AsyncSession, *, year: int) -> list[dict]:
    """Their horizontal bars. Departments with no injuries are left out —
    the chart answers "where are people getting hurt", not "list every
    department"."""
    start, end = _year_bounds(year)
    # The id travels with the label so the bar can be opened onto the records
    # behind it. Grouped by id as well, because two departments may share a
    # name and a chart that merged them would open onto only one of them.
    rows = (await db.execute(text("""
        select i.department_id, coalesce(d.name, 'Not recorded'), count(*)
          from ehs_incidents i
          left join departments d on d.id = i.department_id
         where i.occurred_at >= :start and i.occurred_at < :end
           and i.injury_class is not null
           and i.status <> 'draft'
      group by 1, 2
      order by count(*) desc, 2
    """), {"start": start, "end": end})).all()
    return [{"id": str(dept_id) if dept_id else None, "label": label, "count": n}
            for dept_id, label, n in rows]


async def injured_by_plant_department(db: AsyncSession, *, year: int) -> list[dict]:
    """★ Round 12 and UAT 21: injuries by the plant department they happened
    in — the area of kind Department at or above "where it happened". See
    services/plant_department.py. The bar with no id is "Not in a department":
    no place given, or a place above or outside every department."""
    from app.services.plant_department import NO_DEPARTMENT, PLANT_DEPARTMENT_SQL
    start, end = _year_bounds(year)
    rows = (await db.execute(text(f"""
        select pd.department_id, coalesce(d.name, :none), count(*)
          from ehs_incidents i
          left join ({PLANT_DEPARTMENT_SQL}) pd on pd.location_id = i.location_id
          left join locations d on d.id = pd.department_id
         where i.occurred_at >= :start and i.occurred_at < :end
           and i.injury_class is not null
           and i.status <> 'draft'
      group by 1, 2
      order by count(*) desc, 2
    """), {"start": start, "end": end, "none": NO_DEPARTMENT})).all()
    return [{"id": str(dept_id) if dept_id else None, "label": label, "count": n}
            for dept_id, label, n in rows]


async def _investigation_counts(db: AsyncSession, where: str, params: dict) -> dict:
    """★ UAT 15, question J, for the incidents `where` picks (a constant from
    the caller, with `i` as the alias). Open: reported, its investigation not
    signed. Under investigation: signed, not closed — where it waits while its
    corrective actions are completed and verified. Closed: closed."""
    st = (await db.execute(text(f"""
        select count(*) filter (where i.status <> 'closed' and not signed),
               count(*) filter (where i.status <> 'closed' and signed),
               count(*) filter (where i.status = 'closed')
          from (select i.*, exists (select 1 from ehs_incident_investigations v
                                     where v.incident_id = i.id and v.completed_at is not null) as signed
                  from ehs_incidents i where {where}) i
    """), params)).one()
    return {"open": st[0], "under_investigation": st[1], "closed": st[2]}


async def investigations(db: AsyncSession, *, year: int) -> dict:
    """★ UAT 21: "copy the food safety investigations graph to the HSE 360
    dashboard and use the same math for all incidents that are not classified
    as 'near miss - food safety'." Every incident of the year but the food
    safety near misses, drafts left out as everywhere."""
    from app.services.food_safety import not_near_miss_sql
    start, end = _year_bounds(year)
    return await _investigation_counts(
        db, f"{not_near_miss_sql('i')} and i.occurred_at >= :start and i.occurred_at < :end"
            " and i.status <> 'draft'",
        {"start": start, "end": end})


def _months(year: int) -> dict[str, dict]:
    return {f"{m:02d}": {"month": f"{m:02d}"} for m in range(1, 13)}


async def resolution_by_month(db: AsyncSession, *, year: int) -> list[dict]:
    """Average days to resolve, month by month (round 9 scorecard).

    Kirk's definition: "Total Number of Days for Resolution / Number of
    Incidents created within a month". Three choices, so the figure can be
    checked by hand:

    * The month is the one the incident happened in, at the plant — the date
      the register itself filters by, so opening a month shows these rows.
    * The days run from when the report was sent (`submitted_at`) to its
      closing. A reopened incident's `closed_at` is cleared on reopening and
      stamped again on the last close, so it is the last close that counts.
    * ★ The average is over the closed ones. One still open has no resolution
      time yet; counting it as zero days would make a month with a backlog
      look like a month that resolved everything instantly. How many are still
      open is reported beside it, under the register's own definition of open
      (any status but draft or closed).
    """
    start, end = _year_bounds(year)
    rows = (await db.execute(text("""
        select to_char(timezone('America/Toronto', occurred_at), 'MM') as m,
               count(*)                                   as reported,
               count(*) filter (where status = 'closed' and closed_at is not null) as closed,
               sum(extract(epoch from closed_at - coalesce(submitted_at, created_at)) / 86400.0)
                 filter (where status = 'closed' and closed_at is not null) as days,
               count(*) filter (where status <> 'closed')  as still_open
          from ehs_incidents
         where occurred_at >= :start and occurred_at < :end
           and status <> 'draft'
      group by 1
    """), {"start": start, "end": end})).all()
    out = {m: {**r, "reported": 0, "closed": 0, "average_days": None, "still_open": 0}
           for m, r in _months(year).items()}
    for m, reported, closed, days, still_open in rows:
        out[m].update(reported=reported, closed=closed, still_open=still_open,
                      average_days=(round(max(float(days), 0) / closed, 1) if closed else None))
    return list(out.values())


async def capa_by_month(db: AsyncSession, *, year: int) -> list[dict]:
    """Corrective actions raised, and closed, in each month.

    Closed means closed — verified where verification is asked for — not just
    marked done by the owner. A cancelled one was still raised.
    """
    start, end = _year_bounds(year)
    out = {m: {**r, "created": 0, "resolved": 0} for m, r in _months(year).items()}
    for col, key, extra in (("created_at", "created", ""),
                            ("closed_at", "resolved", "and status = 'closed'")):
        for m, n in (await db.execute(text(f"""
            select to_char(timezone('America/Toronto', {col}), 'MM'), count(*)
              from ehs_actions
             where {col} >= :start and {col} < :end {extra}
          group by 1
        """), {"start": start, "end": end})).all():
            out[m][key] = n
    return list(out.values())


# What "outstanding" means for a corrective action: neither closed nor
# cancelled. Reports' "Corrective actions not closed" is the same condition.
OUTSTANDING_ACTION = "status not in ('closed', 'cancelled')"


async def capa_outstanding(db: AsyncSession) -> int:
    """★ UAT 20 (c20-other): "add a number of Corrective actions that are raised
    and not closed, it would be the total outstanding Corrective actions that
    have not been closed yet." Every one still open today, whenever it was
    raised — not the chart's year. A cancelled action is not outstanding: it
    was decided against, and nobody owes it any more. Done by its owner but
    waiting for verification is outstanding: closed means closed."""
    return (await db.execute(text(
        f"select count(*) from ehs_actions where {OUTSTANDING_ACTION}"))).scalar() or 0


async def assessments_by_month(db: AsyncSession, *, year: int) -> list[dict]:
    """Hazard assessments recorded each month — the same records the chart by
    supervisor counts.

    ★ Round 12, Kirk: "use the create date for reporting and graph purposes."
    A hazard assessment is a hazard recorded on the register, counted in the
    month it was saved. Until round 12 this counted risk scorings, incidents'
    included, by when they were scored."""
    start, end = _year_bounds(year)
    out = {m: {**r, "count": 0, "capa_resolved": 0} for m, r in _months(year).items()}
    for m, n in (await db.execute(text("""
        select to_char(timezone('America/Toronto', created_at), 'MM'), count(*)
          from ehs_hazards
         where created_at >= :start and created_at < :end
      group by 1
    """), {"start": start, "end": end})).all():
        out[m]["count"] = n
    # ★ UAT 14: "add an additional bar for the number of hazard capa's resolved
    # just like the corrective actions" — corrective actions raised on a hazard,
    # closed in the month, counted as the corrective actions chart counts closed.
    for m, n in (await db.execute(text("""
        select to_char(timezone('America/Toronto', closed_at), 'MM'), count(*)
          from ehs_actions
         where source_type = 'hazard' and status = 'closed'
           and closed_at >= :start and closed_at < :end
      group by 1
    """), {"start": start, "end": end})).all():
        out[m]["capa_resolved"] = n
    return list(out.values())


async def hazards_judged_on(db: AsyncSession, *, year: int) -> list[dict]:
    """★ UAT 22 (c22-other): "a circle graph displaying the hazard assessments
    created for the year and graphed based on the 'judged on' category."

    The hazards recorded in the year (created_at, plant time — what the
    hazard assessments chart counts), by what their current risk assessment
    was judged on (`consequence_type`, HSE's "Judged on" list). One not
    assessed yet has no "judged on" and is its own slice, `id` "none" — what
    the register is asked for to open them."""
    from app.crud.hazard import NOT_ASSESSED
    start, end = _year_bounds(year)
    rows = (await db.execute(text("""
        select r.consequence_type, count(*)
          from ehs_hazards h
          left join ehs_risk_assessments r on r.id = h.risk_assessment_id
         where h.created_at >= :start and h.created_at < :end
      group by 1
    """), {"start": start, "end": end})).all()
    labels = await judged_on_labels(db)
    out = [{"id": code or NOT_ASSESSED,
            "label": labels.get(code, code) if code else "Not assessed yet", "count": n}
           for code, n in rows]
    out.sort(key=lambda r: (r["id"] == NOT_ASSESSED, -r["count"], r["label"]))
    return out


async def judged_on_labels(db: AsyncSession) -> dict[str, str]:
    """HSE's wording for each "Judged on" code: the list under Settings →
    Lists (retired entries too — a hazard judged on one keeps its name), the
    matrix's five where the list does not name them."""
    from app.api.v1.risk import _BUILT_IN_LABELS
    labels = dict(_BUILT_IN_LABELS)
    labels.update(dict((await db.execute(text(
        "select code, label from ehs_vocabulary_items where vocabulary_code = 'consequence_type'"
    ))).all()))
    return labels


async def hazards_by_month(db: AsyncSession, *, year: int) -> list[dict]:
    """★ UAT 22 (c22-other): "a bar graph displaying the Hazard assessment
    created and eliminated each month like the 'Corrective actions raised and
    closed'". Created: recorded in the month (as the hazard assessments chart).
    Eliminated: hazards eliminated now, in the month they were marked so (see
    crud.hazard.ELIMINATED_AT_SQL) — like closed on the corrective actions
    chart, one taken back off eliminated no longer counts."""
    from app.crud.hazard import ELIMINATED_AT_SQL
    start, end = _year_bounds(year)
    out = {m: {**r, "created": 0, "eliminated": 0} for m, r in _months(year).items()}
    for m, n in (await db.execute(text("""
        select to_char(timezone('America/Toronto', created_at), 'MM'), count(*)
          from ehs_hazards
         where created_at >= :start and created_at < :end
      group by 1
    """), {"start": start, "end": end})).all():
        out[m]["created"] = n
    at = ELIMINATED_AT_SQL.format(h="h")
    for m, n in (await db.execute(text(f"""
        select to_char(timezone('America/Toronto', {at}), 'MM'), count(*)
          from ehs_hazards h
         where h.status = 'eliminated' and {at} >= :start and {at} < :end
      group by 1
    """), {"start": start, "end": end})).all():
        out[m]["eliminated"] = n
    return list(out.values())


async def hazards_not_eliminated(db: AsyncSession) -> int:
    """★ UAT 22: "the number created and not eliminated, any year" — every
    hazard on the register today whose status is not eliminated: open,
    controlled, and closed by HSE's review (a controlled hazard is still
    there). The register opens the same with `not_eliminated=true`."""
    return (await db.execute(text(
        "select count(*) from ehs_hazards where status <> 'eliminated'"))).scalar() or 0


def month_bounds(year: int, month: int) -> tuple[datetime, datetime]:
    last = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1))
    return day_bounds(date(year, month, 1), last)


# ★ UAT 19: where each part of the chart by supervisor opens.
SUPERVISOR_PATHS = {"near_miss": "/incidents/{id}", "hazard_assessment": "/hazards/{id}",
                    "toolbox_talk": "/toolbox-talks?delivery={id}"}


async def _supervisors(db: AsyncSession) -> list:
    """Who counts as a supervisor on the chart: a supervisory role (either
    route to it), or ★ UAT 20 somebody who has staff reporting to them — HSE's
    own test: "she does not have any staff that report to her"."""
    from app.crud.toolbox import SUPERVISORY_ROLES
    from app.services.notify import by_roles
    ids = {u.id for u in await by_roles(db, SUPERVISORY_ROLES)}
    ids |= set((await db.execute(text(
        "select distinct supervisor_id from users"
        " where supervisor_id is not null and is_active"))).scalars().all())
    return list(ids)


async def _supervisor_records(db: AsyncSession, *, year: int, month: int) -> dict[str, list[tuple]]:
    """The records the chart by supervisor counts, part by part, as
    (column, id, reference, title, when). See supervisor_activity for whose
    column a record goes in.

    ★ UAT 19: the chart counts these rows and opening a column part lists the
    same rows — one query each, so the two cannot drift apart.
    """
    start, end = month_bounds(year, month)
    params = {"start": start, "end": end, "sups": await _supervisors(db)}

    def is_sup(alias: str) -> str:
        return f"{alias}.id = any(cast(:sups as uuid[]))"

    # ★ UAT 20: somebody with no supervisor gets a column of their own, by
    # name, instead of "No supervisor set".
    near = (await db.execute(text(f"""
        select case when i.is_anonymous or u.id is null then null
                    when {is_sup('u')} then u.id
                    when u.supervisor_id is not null then u.supervisor_id
                    else u.id end,
               i.id, i.incident_no, i.title, coalesce(i.submitted_at, i.created_at)
          from ehs_incidents i
          left join users u on u.id = i.reported_by
         where i.form_kind = 'near_miss' and i.status <> 'draft'
           and coalesce(i.submitted_at, i.created_at) >= :start
           and coalesce(i.submitted_at, i.created_at) < :end
    """), params)).all()

    # ★ UAT 20: "HAZ-2026-0032 should show as belonging to Ken … ken is a
    # supervisor". HSE recorded it and made Ken its owner; HSE is not a
    # supervisor and reports to nobody, so it went to "No supervisor set".
    # Where whoever recorded it has no supervisor, a supervisor who owns the
    # hazard is next; failing that, the person who recorded it.
    hazards = (await db.execute(text(f"""
        select case when u.id is not null and {is_sup('u')} then u.id
                    when u.supervisor_id is not null then u.supervisor_id
                    when o.id is not null and {is_sup('o')} then o.id
                    else u.id end,
               h.id, h.hazard_no, h.title, h.created_at
          from ehs_hazards h
          left join users u on u.id = h.created_by
          left join users o on o.id = h.owner_id
         where h.created_at >= :start and h.created_at < :end
    """), params)).all()

    talks = (await db.execute(text("""
        select d.supervisor_id, d.id, k.talk_no, k.title, d.held_at
          from ehs_tbt_deliveries d
          left join ehs_toolbox_talks k on k.id = d.talk_id
         where d.status = 'delivered' and d.held_at >= :start and d.held_at < :end
    """), params)).all()
    return {"near_miss": near, "hazard_assessment": hazards, "toolbox_talk": talks,
            "_sups": params["sups"]}


async def supervisor_records(db: AsyncSession, *, year: int, month: int,
                             supervisor_id: object | None, part: str) -> list[dict]:
    """★ UAT 19: the records behind one part of one column — what clicking it
    shows. `supervisor_id` is the column's person (a supervisor, or ★ UAT 20
    somebody with none who recorded them); None is "No supervisor set"."""
    rows = (await _supervisor_records(db, year=year, month=month))[part]
    want = str(supervisor_id) if supervisor_id else None
    out = [{"id": str(rid), "ref": ref, "title": title,
            "at": at.isoformat() if at is not None else None,
            "path": SUPERVISOR_PATHS[part].format(id=rid)}
           for sup, rid, ref, title, at in rows if (str(sup) if sup else None) == want]
    out.sort(key=lambda r: r["at"] or "", reverse=True)
    return out


async def supervisor_activity(db: AsyncSession, *, year: int, month: int) -> dict:
    """Near misses, hazard assessments and toolbox talks for one month, by
    supervisor (round 9; round 10 q10-supervisors).

    A supervisor is somebody with a supervisory role or ★ (UAT 20) with staff
    reporting to them. Whose column a record goes in:

    * a near miss — the reporter's supervisor, counted by when it was sent;
    * a hazard assessment — a hazard recorded on the register, in the column of
      the supervisor of whoever recorded it, counted by when it was saved;
      ★ UAT 20: where they have no supervisor, the hazard's owner if the owner
      is a supervisor (HAZ-2026-0032: recorded by HSE, owned by Ken);
    * a toolbox talk — the supervisor who held it;
    * ★ round 12 (the defaults Kirk accepted): a supervisor's own near misses
      and hazards go in their own column, not their manager's. Ken recorded a
      hazard in November and his column said 0: it was counted as a risk
      scoring, in the column of whoever supervises Ken.
    * ★ UAT 20: "If this happens to staff who do not have supervisor security,
      instead of displaying this in the 'No supervisor set' add the persons
      name who created this hazard assessment." Somebody with no supervisor
      and not one themselves gets a column under their own name (`own`).

    ★ "Supervisor" is `users.supervisor_id` as it is *now*. Somebody who moves
    team takes their earlier months with them; the chart answers "how is each
    team doing", read through today's reporting lines.

    ★ An anonymous near miss never goes in its reporter's supervisor's column,
    even though the reporter's id is kept: a column of one next to an anonymous
    report would say who wrote it — nor, now, in the reporter's own. It stays
    in "No supervisor set", with records whose person is not known. Drafts are
    not counted.
    """
    cols: dict[object, dict] = {}

    def bucket(sup_id) -> dict:
        return cols.setdefault(sup_id, {
            "supervisor_id": str(sup_id) if sup_id else None,
            "near_miss": 0, "hazard_assessment": 0, "toolbox_talk": 0})

    records = await _supervisor_records(db, year=year, month=month)
    sups = set(records.pop("_sups"))
    for part, rows in records.items():
        for sup, *_ in rows:
            bucket(sup)[part] += 1

    ids = [k for k in cols if k is not None]
    names = {}
    if ids:
        names = dict((await db.execute(
            text("select id, full_name from users where id = any(:ids)"),
            {"ids": ids})).all())
    rows = [{**c, "name": names.get(k) or "Unknown person", "own": k not in sups}
            for k, c in cols.items() if k]
    rows.sort(key=lambda r: (r["own"], -(r["near_miss"] + r["hazard_assessment"] + r["toolbox_talk"]),
                             r["name"]))
    unassigned = cols.get(None)
    return {
        "month": f"{year}-{month:02d}",
        "rows": rows,
        "unassigned": ({**unassigned, "name": "No supervisor set", "own": False}
                       if unassigned else None),
    }


async def jhsc_attendance(db: AsyncSession, *, year: int) -> dict:
    """Attendance at each meeting, against the size of the committee.

    Their sheet plots attendance against total membership. `invited` is the
    attendance sheet's own length rather than today's roster size, so a meeting
    held before somebody joined is not scored against a committee they were not
    on yet.

    A year with no meetings reports that in words. Returning twelve zeroes
    would draw a committee that met and nobody came, which is a different and
    much more alarming statement.
    """
    from app.crud import jhsc as jhsc_crud

    months = await jhsc_crud.attendance_by_month(db, year=year)
    composition = await jhsc_crud.composition(db)
    if not months:
        return {
            "available": False,
            "reason": ("No committee meetings have been recorded for this year yet."
                       if composition["total"]
                       else "The committee roster has not been set up yet."),
            "months": [],
            "members": composition["total"],
        }
    return {
        "available": True,
        "reason": None,
        "months": months,
        "members": composition["total"],
    }


# ── This month against last (UAT 14) ────────────────────────────────────────

def _this_and_last(year: int) -> tuple[tuple[int, int], tuple[int, int]]:
    """The month the figures are for — this one, or looking back at another
    year, its December, as the scorecard's colour is — and the one before it,
    which for January is the December before."""
    today = plant_today()
    m = today.month if year == today.year else 12
    return (year, m), ((year, m - 1) if m > 1 else (year - 1, 12))


async def _month_counts(db: AsyncSession, y: int, m: int) -> dict[str, int]:
    start, end = month_bounds(y, m)
    p = {"start": start, "end": end}
    inc = (await db.execute(text("""
        select count(*) filter (where injury_class is not null),
               count(*) filter (where injury_class = 'first_aid'),
               count(*) filter (where injury_class = 'medical_aid'),
               count(*) filter (where injury_class = 'lost_time'),
               count(*) filter (where form_kind = 'near_miss')
          from ehs_incidents
         where occurred_at >= :start and occurred_at < :end and status <> 'draft'
    """), p)).one()
    capa = (await db.execute(text(
        "select count(*) from ehs_actions where created_at >= :start and created_at < :end"), p)).scalar()
    hazards = (await db.execute(text(
        "select count(*) from ehs_hazards where created_at >= :start and created_at < :end"), p)).scalar()
    return {"injuries": inc[0], "first_aid": inc[1], "medical_aid": inc[2], "lost_time": inc[3],
            "near_misses": inc[4], "capa_raised": capa or 0, "assessments": hazards or 0}


async def month_on_month(db: AsyncSession, *, year: int) -> dict:
    """★ UAT 14: "on each current graphic, add a small font counting the number
    for each month and put an indicator arrow if that is an increase or a
    decrease over the previous month." Each figure counted the way its own
    box or chart counts it: injuries by when they happened, drafts left out;
    corrective actions and hazard assessments by when they were raised."""
    (y, m), (py, pm) = _this_and_last(year)
    return {"month": f"{y}-{m:02d}", "previous": f"{py}-{pm:02d}",
            "this": await _month_counts(db, y, m), "last": await _month_counts(db, py, pm)}


# ── The Food Safety dashboard (UAT 14) ───────────────────────────────────────

def _pct(now: int, before: int) -> float | None:
    """The change as a percentage of last month; None when last month had none,
    where a percentage means nothing."""
    return round((now - before) * 100.0 / before, 1) if before else None


async def food_safety(db: AsyncSession, *, year: int) -> dict:
    """Kirk's list, in order: the near misses this year; this month against
    last; the risk ratings; the investigations open, pending and closed; the
    corrective actions raised on them; the month by month count; and the
    average days to resolve, worked out as for every incident."""
    from app.services.food_safety import near_miss_sql
    fs = near_miss_sql("i")
    start, end = _year_bounds(year)
    p = {"start": start, "end": end}
    in_year = f"{fs} and i.occurred_at >= :start and i.occurred_at < :end and i.status <> 'draft'"

    total = (await db.execute(text(f"select count(*) from ehs_incidents i where {in_year}"), p)).scalar() or 0

    (y, m), (py, pm) = _this_and_last(year)
    async def month(yy: int, mm: int) -> int:
        s, e = month_bounds(yy, mm)
        return (await db.execute(text(
            f"select count(*) from ehs_incidents i where {fs} and i.status <> 'draft'"
            " and i.occurred_at >= :s and i.occurred_at < :e"), {"s": s, "e": e})).scalar() or 0
    now, before = await month(y, m), await month(py, pm)

    # The latest assessment of each, as the register reads it.
    bands = {b: 0 for b in ("critical", "high", "medium", "low")}
    # ★ UAT 21: "small numbers in the top right corner of each risk box that
    # displays the currently open items in each risk category" — open meaning
    # not closed, as on the register.
    bands_open = dict(bands)
    not_assessed = 0
    for band, n, still_open in (await db.execute(text(f"""
        select a.band, count(*), count(*) filter (where i.status <> 'closed')
          from ehs_incidents i
          left join lateral (
                select band from ehs_food_safety_assessments f
                 where f.incident_id = i.id order by f.assessed_at desc limit 1) a on true
         where {in_year}
      group by 1
    """), p)).all():
        if band is None:
            not_assessed = n
        else:
            bands[band] = n
            bands_open[band] = still_open

    # ★ UAT 21: "a graph of food safety near misses by department … show the
    # risk rating by department … for example, dryer has 1 critical, 2 high 1
    # medium and 1 low". The plant department of where it happened (see
    # services/plant_department.py), by each one's latest assessment. Those
    # not assessed yet have no rating to show; the note says how many.
    from app.services.plant_department import NO_DEPARTMENT, PLANT_DEPARTMENT_SQL
    by_dept: dict[str | None, dict] = {}
    for dept_id, label, band, n in (await db.execute(text(f"""
        select pd.department_id, coalesce(d.name, :none), a.band, count(*)
          from ehs_incidents i
          join lateral (
                select band from ehs_food_safety_assessments f
                 where f.incident_id = i.id order by f.assessed_at desc limit 1) a on true
          left join ({PLANT_DEPARTMENT_SQL}) pd on pd.location_id = i.location_id
          left join locations d on d.id = pd.department_id
         where {in_year}
      group by 1, 2, 3
    """), {**p, "none": NO_DEPARTMENT})).all():
        key = str(dept_id) if dept_id else None
        row = by_dept.setdefault(key, {"id": key, "label": label, "critical": 0, "high": 0,
                                       "medium": 0, "low": 0})
        row[band] = n
    by_department = sorted(
        by_dept.values(),
        key=lambda r: (r["id"] is None, -sum(r[b] for b in bands), r["label"]))

    # ★ UAT 15, question J — see _investigation_counts.
    investigations_fs = await _investigation_counts(db, in_year, p)

    capa = (await db.execute(text(f"""
        select count(*) filter (where a.status <> 'cancelled'),
               count(*) filter (where a.status = 'closed'),
               count(*) filter (where a.status in ('open', 'in_progress', 'pending_verification'))
          from ehs_actions a join ehs_incidents i on a.source_type = 'incident' and a.source_id = i.id
         where {in_year}
    """), p)).one()

    by_month = {f"{k:02d}": 0 for k in range(1, 13)}
    for mm, n in (await db.execute(text(f"""
        select to_char(timezone('America/Toronto', i.occurred_at), 'MM'), count(*)
          from ehs_incidents i where {in_year} group by 1
    """), p)).all():
        by_month[mm] = n

    # The same sum as resolution_by_month: report sent to its last close, over
    # the closed ones only.
    closed, days = (await db.execute(text(f"""
        select count(*) filter (where i.status = 'closed' and i.closed_at is not null),
               sum(extract(epoch from i.closed_at - coalesce(i.submitted_at, i.created_at)) / 86400.0)
                 filter (where i.status = 'closed' and i.closed_at is not null)
          from ehs_incidents i where {in_year}
    """), p)).one()

    # ★ UAT 22 (c22-other): "add outstanding near misses that are raised and
    # not closed, any year" — every food safety near miss sent and not closed
    # today, whenever it happened, as the corrective actions' outstanding.
    outstanding = (await db.execute(text(
        f"select count(*) from ehs_incidents i where {fs} and i.status not in ('draft', 'closed')"
    ))).scalar() or 0

    return {
        "year": year, "total": total, "outstanding": outstanding,
        "month": {"month": f"{y}-{m:02d}", "count": now, "previous": f"{py}-{pm:02d}",
                  "previous_count": before, "change_percent": _pct(now, before)},
        "bands": bands, "bands_open": bands_open, "not_assessed": not_assessed,
        "by_department": by_department,
        "investigations": investigations_fs,
        "capa": {"created": capa[0], "completed": capa[1], "outstanding": capa[2]},
        "by_month": [{"month": k, "count": v} for k, v in by_month.items()],
        "average_days": round(max(float(days), 0) / closed, 1) if closed else None,
        "resolved": closed or 0,
    }
