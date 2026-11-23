"""Describe what a caller may query: the schema the assistant's planner is shown.

Moved unchanged from epms-api/app/api/v1/assistant_query.py (assistant split,
step 2, 2026-11-23) so every service's /assistant-data/schema builds it the
same way. Filtered by the caller's permissions: an entity the user may not view
is never named, so the planner cannot propose a query the user would be denied.
"""
import sqlalchemy as sa

from uniops_assistant_query.ontology import REGISTRY, may_view
# A field marked `enumerate` is listed with its real values, but only if there
# are few enough to be a vocabulary rather than a data dump. Past this, the
# planner is better off filtering with `like`.
_MAX_ENUMERATED = 60


async def _distinct_values(db, entity, field_name: str, scope: dict) -> list[str] | None:
    """The values this caller could actually encounter in a column.

    Scoped like any other read: the list of departments someone can see should
    not be wider than the documents they can see. Returns None when there are
    too many to be useful as a vocabulary.
    """
    col = getattr(entity.model, field_name)
    stmt = sa.select(col).where(col.is_not(None)).distinct().limit(_MAX_ENUMERATED + 1)
    stmt = await entity.apply_scope(stmt, scope, db)
    rows = (await db.execute(stmt)).scalars().all()
    if len(rows) > _MAX_ENUMERATED:
        return None
    return sorted(str(r) for r in rows if str(r).strip())


async def _describe_field(db, entity, name, f, scope) -> dict:
    out: dict = {"kind": f.kind, "label": f.label}
    if f.value_labels:
        # Both directions: the planner filters on the code, and whatever reports
        # the result needs to say what the code means.
        out["value_labels"] = {k: v for k, v in f.value_labels}
    if f.value_notes:
        # What the codes mean beyond their names — for the planner (ISS-0013).
        out["value_notes"] = {k: v for k, v in f.value_notes}
    if f.values:
        out["values"] = list(f.values)
    elif f.enumerate_values:
        values = await _distinct_values(db, entity, name, scope)
        if values:
            # Named explicitly so the planner filters on a value that exists
            # rather than on the words the question happened to use.
            out["values"] = values
            out["values_are_complete"] = True
    return out


async def describe(db, scope: dict, app: str | None = None,
                   only: frozenset[str] | set[str] | None = None) -> dict:
    """The queryable entities this caller may actually reach.

    `app` leaves out what that app's assistant does not use (hidden_in_apps).
    `only` limits the list to the entities a service serves itself; entities
    it registers just so links can reach them are not listed.
    """
    perms = scope.get("perms", {})
    entities = []
    for entity in REGISTRY.values():
        if only is not None and entity.name not in only:
            continue
        if not may_view(entity, perms):
            continue
        if app and app in entity.hidden_in_apps:
            continue
        entities.append({
            "name": entity.name,
            "label": entity.label,
            "date_field": entity.date_field,
            "fields": {
                name: await _describe_field(db, entity, name, f, scope)
                for name, f in entity.fields.items()
            },
            "metrics": {
                key: {"label": m.label} for key, m in entity.metrics.items()
            },
            # Declared relationships, and they can be walked: a field on the far
            # side is addressed as "<link>.<field>", up to three hops. This is
            # the only way to reach facts the entity does not carry itself —
            # purchase_orders has no department column, so grouping orders by
            # department means going through originating_pr.
            "links": {
                key: {"target": ln.target, "cardinality": ln.cardinality,
                      "label": ln.label, "traversable": True,
                      "example": f"{key}.<field of {ln.target}>"}
                for key, ln in entity.links.items()
                # Do not advertise a hop into something this caller cannot see.
                if may_view(REGISTRY[ln.target], perms)
            },
        })
    return {"entities": entities}
