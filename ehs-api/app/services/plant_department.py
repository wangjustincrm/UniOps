"""The plant department an incident happened in.

★ Round 12 (q12-other): "create a graph like 'injured by department' but count
the injuries by Department. Use the settings/plant registry as the data source
and only count plant areas that have a 'kind' marked with 'department'." And
UAT 21: "there are 52 injuries that a department is not recorded … the list of
incidents related all have departments listed in the 'where it happened'."

HSE's "department" here is the plant area of kind Department — Dryer,
Packaging, Evaporator — not the department on a person's staff record. An
incident's plant department is the nearest area of that kind at or above the
place it happened: "Production › Dryer › 4.5 Meter" is in Dryer. A place above
or outside every department ("Production" on its own, the Parking Lot) has
none, and neither has an incident with no place.

Read from the live tree by id, so renaming "104 – Packaging" to "Packaging"
moves nothing: the bar keeps its incidents and takes the new name.

One SQL text for the charts and for the lists they open, so the two agree.
"""

# location_id -> department_id: every location, paired with the nearest
# Department-kind area at or above it. Locations with none are absent.
PLANT_DEPARTMENT_SQL = """
    with recursive up(start_id, id, parent_id, level, depth) as (
            select l.id, l.id, l.parent_id, l.level, 0 from locations l
        union all
            select up.start_id, p.id, p.parent_id, p.level, up.depth + 1
              from up join locations p on p.id = up.parent_id
             where up.level <> 'department' and up.depth < 20
    )
    select distinct on (start_id) start_id as location_id, id as department_id
      from up where level = 'department'
  order by start_id, depth
"""

NO_DEPARTMENT = "Not in a department"


def in_department_sql(alias: str, param: str) -> str:
    """Incidents (`alias` a constant from the caller) whose place is in the
    plant department bound as `:param`."""
    return (f"{alias}.location_id in (select pd.location_id from ({PLANT_DEPARTMENT_SQL}) pd"
            f" where pd.department_id = :{param})")


def outside_departments_sql(alias: str) -> str:
    """Incidents with no place, or a place in no plant department — the bar
    the charts call "Not in a department"."""
    return (f"({alias}.location_id is null or {alias}.location_id not in"
            f" (select pd.location_id from ({PLANT_DEPARTMENT_SQL}) pd))")
