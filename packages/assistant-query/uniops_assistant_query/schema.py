"""Describe what a caller may query: the schema the assistant's planner is shown.

Moved unchanged from epms-api/app/api/v1/assistant_query.py (assistant split,
step 2, 2026-11-23) so every service's /assistant-data/schema builds it the
same way. Filtered by the caller's permissions: an entity the user may not view
is never named, so the planner cannot propose a query the user would be denied.
"""
import dataclasses

import sqlalchemy as sa

from uniops_assistant_query.ontology import REGISTRY, Entity, Field, Link, Metric, may_view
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


# ── The definitions themselves: what an entity is, for the assistant's own code ──

# Not the data behind an entity (its model, its columns, its scope) nor who may see it.
_KEPT = ("label", "date_field", "nullable_axis_ok", "default_filter", "default_filter_note",
         "default_filter_stand_down", "amount_excludes", "hidden_in_apps")


def definitions(only: frozenset[str] | set[str] | None = None) -> dict:
    """A service's entities as declared, the same for everyone: names, labels and kinds,
    no data. The assistant reads a result with them (which field is a document number,
    which metric is a sum); what a caller may query is describe()."""
    return {"entities": [{
        "name": e.name, **{k: getattr(e, k) for k in _KEPT},
        "fields": {n: _without_words(f) for n, f in e.fields.items()},
        "metrics": {n: _without_words(m) for n, m in e.metrics.items()},
        # `open` only where it is set: a reader that does not know it reads the rest as before.
        "links": {n: {"target": ln.target, "cardinality": ln.cardinality, "label": ln.label,
                      **({"open": True} if ln.open else {})}
                  for n, ln in e.links.items()},
        "words": {"fields": _words_of(e.fields), "metrics": _words_of(e.metrics)},
    } for e in REGISTRY.values() if only is None or e.name in only]}


# The names people are shown travel beside the fields, not inside them: a reader built
# before they existed takes every key of a field and would refuse one it does not know,
# and a service that sends none is read as having none.
_WORDS = ("short", "zh")


def _without_words(spec) -> dict:
    return {k: v for k, v in dataclasses.asdict(spec).items() if k not in _WORDS}


def _words_of(specs: dict) -> dict:
    out = {n: {k: getattr(s, k) for k in _WORDS if getattr(s, k, None)} for n, s in specs.items()}
    return {n: w for n, w in out.items() if w}


def _tuples(value):
    return tuple(_tuples(v) for v in value) if isinstance(value, (list, tuple)) else value


def _from(cls, raw: dict):
    return cls(**{k: _tuples(v) for k, v in raw.items()})


def entity_of(raw: dict) -> Entity:
    """The Entity a definition describes: nothing can be queried through it."""
    words = raw.get("words") or {}
    named = {k: words.get(k) or {} for k in ("fields", "metrics")}
    return Entity(
        name=raw["name"], model=None, perm_key=(), apply_scope=None,
        **{k: _tuples(raw[k]) for k in _KEPT},
        fields={n: _from(Field, {**f, **named["fields"].get(n, {})})
                for n, f in raw["fields"].items()},
        metrics={n: _from(Metric, {**m, **named["metrics"].get(n, {})})
                 for n, m in raw["metrics"].items()},
        links={n: Link(name=n, target=ln["target"], cardinality=ln["cardinality"],
                       local="", remote="", label=ln["label"], open=ln.get("open") is True)
               for n, ln in raw["links"].items()})
