"""The ontology machinery: field kinds, entity shapes and the strict YAML loader.

Moved here unchanged from epms-api/app/core/ontology.py (2026-11-23, step 1 of the
assistant split) so the query engine and every service that answers the
assistant can share ONE copy. What stays in each service is what only it can
know: its ORM classes, its row-scope callables (who may see which row) and the
list of YAML files it owns. A service builds its registry with
``build(paths, models, scopes)`` and installs it with ``install(...)``; the
engine reads the installed registry. One service per process, so one registry.

Resolution is strict on purpose. A field naming a column the model does not
have, a metric over an undeclared field, a link pointing at nothing: all of them
raise at import time. The alternative is a confusing 422 the first time someone
happens to ask a question that touches the mistake, which could be months later.
"""
import re
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Callable

import sqlalchemy as sa
import yaml
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import column_property, declarative_base

from uniops_assistant_query import doc_numbers
# Field kinds drive both output formatting and which operators the validator
# accepts (see controlled_query._OPS_BY_KIND).
TEXT = "text"
ENUM = "enum"
MONEY = "money"
DATE = "date"
DATETIME = "datetime"
BOOL = "bool"
INT = "int"

_KINDS = frozenset({TEXT, ENUM, MONEY, DATE, DATETIME, BOOL, INT})

# Tables owned by other services are mapped here, on their own metadata — see
# _model_for_table. Never the application Base.
_ExternalBase = declarative_base()
_AGG_FNS = frozenset({"sum", "count", "avg", "median", "min", "max", "count_distinct"})
_CARDINALITIES = frozenset({"one_to_many", "many_to_one"})

_SA_TYPES = {
    TEXT: sa.String, ENUM: sa.String, MONEY: sa.Numeric, DATE: sa.Date,
    DATETIME: sa.DateTime(timezone=True), BOOL: sa.Boolean, INT: sa.Integer,
    # Only reachable from an `internal: true` field — deliberately absent from
    # _KINDS, so a planner-visible column can never be one. A join key mapped as
    # text would compare a str against a Postgres uuid and fail in the database
    # rather than here.
    "uuid": PGUUID(as_uuid=True),
}

# Built classes are cached: load() runs once at import, but the tests call it
# again with other files, and re-declaring a table on the same metadata raises.
_TABLE_MODELS: dict[str, type] = {}


def _model_for_table(table: str, fields: dict, where: str) -> type:
    """Map a table this service does not own, from the ontology's own field list.

    Deliberately on a metadata of its own rather than the application Base: these
    tables belong to finance-api and mrp-api, who own their migrations. Putting
    them on the shared Base would put them in create_all, and this service would
    start creating another service's tables in any fresh database.
    """
    if table in _TABLE_MODELS:
        return _TABLE_MODELS[table]

    cols: dict = {
        "__tablename__": table,
        # Every table reached this way is keyed on id. SQLAlchemy needs a primary
        # key to map at all, and the row scopes all filter on it.
        "id": sa.Column(PGUUID(as_uuid=True), primary_key=True),
    }
    for fname, fspec in fields.items():
        if fname == "id":
            continue
        kind = fspec.get("kind")
        _require(kind in _SA_TYPES, f"{where}.{fname}: unknown kind {kind!r}")
        expr = fspec.get("expr")
        if expr:
            # A column the owning service should have but does not. The BOM
            # default flag is the case this exists for: it lives on the NC
            # mirror and the sync never carried it into `boms`, so without this
            # there is no way to ask which version is the real one — and no way
            # to ask about the others either, which is worse.
            #
            # The SQL comes from the ontology file, never from a request. A
            # request cannot reach this: the planner chooses field NAMES from a
            # fixed list and never writes SQL.
            cols[fname] = column_property(
                sa.literal_column(f"({expr})", type_=_SA_TYPES[kind]))
        else:
            cols[fname] = sa.Column(_SA_TYPES[kind], nullable=True)

    model = type(f"Ext_{table}", (_ExternalBase,), cols)
    _TABLE_MODELS[table] = model
    return model


# ── Shapes ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Field:
    kind: str
    label: str
    values: tuple[str, ...] = ()
    # Ask the schema endpoint to list this column's actual values. For a field
    # with few distinct values — departments, cost centres — the names matter as
    # much as the column does: someone asking in Chinese about 工程部 means the
    # row recorded as "Engineering", and a planner that has only seen the field
    # name will filter on the words it was given and find nothing.
    enumerate_values: bool = False
    # Computed here rather than stored by the owning service — so it has no row
    # in information_schema and the drift checks must skip it.
    is_expression: bool = False
    # What a coded value MEANS. A stored 4 is "Service"; without the mapping the
    # column is unanswerable in both directions — the planner cannot turn a
    # question about services into type=4, and nothing can report a 4 back as
    # anything but 4. Asked what procurement types exist, the assistant said the
    # system has none, because all it could see was an integer column.
    value_labels: tuple[tuple[str, str], ...] = ()
    # What a code means beyond its name, for the planner and the narrator ONLY.
    # value_labels is the name the page shows ("Issued"); the explanation used
    # to be in the same string, and a status column printed "Issued to the
    # vendor and still open … (po_line.outstanding_qty) …" in every row
    # (ISS-0013). Written in YAML as `code: {label: ..., note: ...}`.
    value_notes: tuple[tuple[str, str], ...] = ()
    # The kind of document number this column holds (PR, PO, GR, PA, INV,
    # AGR). An exact match on it is normalised first (core.doc_numbers), so
    # "pr20260928-0001" finds PR-20260928-0001 (ISS-0024).
    doc_number: str | None = None
    # (rule id, English sentence, Chinese sentence): said under every answer
    # that lists this field's values (a query grouped by it). "What procurement
    # types are there?" answered as a count per type left out that Type 1
    # cannot be chosen in EPMS in 1 of 7 tries — a label the narrator might
    # repeat is not enough, so the sentence is added in code (ISS-0008). The
    # rule id names the rule-registry card whose test pins the statement.
    when_listed: tuple[str, str, str] | None = None
    # A date that can lie ahead — a due date, a needed-by date. "This month"
    # on it is the whole calendar month, not the month to today (ISS-0035);
    # see controlled_query.calendar_range(whole=...).
    scheduled: bool = False
    # What a person is shown for this field. `label` is written for the planner
    # and can be a paragraph: cut at its first clause it became "overdue = true =
    # True" and "For an invoice on a paid" in answers (ISS-0035, ISS-0059).
    # `short` is the name on the screen, which stays as shown in a Chinese text
    # too; `zh` is for a field no screen names. Both optional, see words().
    short: str | None = None
    zh: str | None = None

    def words(self, lang: str = "en") -> str:
        """The field's name in text a person reads."""
        if lang == "zh" and self.zh:
            return self.zh
        return self.short or _first_clause(self.label)


def _first_clause(label: str) -> str:
    """The start of a label written for the planner, when no short name is given."""
    words = " ".join((label or "").split())
    return re.split(r" \(| —|\. |: |; |, ", words, maxsplit=1)[0].strip().rstrip(".")


@dataclass(frozen=True)
class Metric:
    fn: str
    field: str  # a declared field name, or "*" for count
    label: str
    # For an amount of money: the field (or many-to-one link path) holding its
    # currency. The executor splits such a metric by that field, so amounts in
    # different currencies are never added together (ISS-0035). Declared, not
    # inferred from the field kind: quantities are stored as `money` too.
    currency: str | None = None
    # The metric's name in Chinese: a Chinese answer gave the change under
    # "Total ordered amount including tax" (ISS-0021).
    zh: str | None = None

    def words(self, lang: str = "en") -> str:
        return self.zh if lang == "zh" and self.zh else self.label


@dataclass(frozen=True)
class Link:
    """A traversable relationship. Declared now, joined later.

    Nothing executes links yet — the query layer is still single-entity. They are
    declared and validated ahead of that so the shape of the chain is written
    down once, while the people who know it are still looking at this code.
    """
    name: str
    target: str
    cardinality: str
    local: str   # column on THIS entity's model
    remote: str  # column on the target's model
    label: str
    # Walked by anyone who may see this entity, whatever the far side needs (`open: true`
    # in the ontology): only for what a row is booked to, named as the pages name it to
    # the same people — a budget's cost centre code. Every other link leads only to what
    # the caller may see (engine._refuse_unseen, ISS-0288).
    open: bool = False


@dataclass(frozen=True)
class Entity:
    name: str
    model: type
    label: str
    # One key, or several of which ANY grants access. Budget is the reason for
    # the plural: the matrix splits it into finance.budget.view_all and
    # finance.budget.view_dept, held by disjoint sets of roles — finance holds
    # the first, everyone else the second, and system_admin neither. A single
    # key would have locked out whichever half it did not name, which is how
    # the budget entities first shipped invisible to the admin asking about them.
    perm_key: tuple[str, ...]
    apply_scope: Callable  # async (Select, scope, AsyncSession) -> Select
    date_field: str
    fields: dict[str, Field] = dc_field(default_factory=dict)
    metrics: dict[str, Metric] = dc_field(default_factory=dict)
    links: dict[str, Link] = dc_field(default_factory=dict)
    # The yaml acknowledged that date_field can be NULL. Kept on the entity so
    # the check against real data can tell "we looked and accepted this" from
    # "nobody has looked yet".
    nullable_axis_ok: bool = False
    # A condition applied only when the caller said nothing about this field.
    #
    # Different from a scope, and the difference is the whole point. A scope is a
    # boundary and cannot be opted out of. This is a safe DEFAULT: without it,
    # "what is CF0063 made of" silently merges six versions of the recipe; with
    # it as a scope, "how many versions does CS0026 have" answers 1 when the
    # truth is 7. Neither is acceptable, so the rule is: assume the default
    # version unless the question is about versions, in which case get out of
    # the way.
    default_filter: tuple[str, object] | None = None
    default_filter_note: str = ""
    # Fields whose mention means the question is ABOUT this dimension, so the
    # default must not be applied. Declared rather than inferred: "version" is
    # such a field and shares no prefix with "is_default".
    default_filter_stand_down: tuple[str, ...] = ()
    # Statuses an AMOUNT leaves out unless the question is about status: a
    # cancelled, rejected or draft document is not money spent or owed. The
    # totals that included two cancelled POs (ISS-0057) and the vendor ranking
    # that counted every status (ISS-0032) are what this answers. (field path,
    # values, note) — the note is said in the answer, like default_filter's.
    # Decided by the product owner 2026-10-21.
    amount_excludes: tuple[str, tuple[str, ...], str] | None = None
    # Apps (the panel's context.app) whose assistant does not see this entity
    # at all. Finance's AP copy of the invoices is kept out of EPMS, where it
    # was picked instead of `invoice` and gave different answers (ISS-0015).
    hidden_in_apps: tuple[str, ...] = ()


# Filled during _build_entity, drained by load() once every entity exists: a
# date_field that reaches through a link cannot be checked until its target has
# been built.
_deferred_axis_checks: list[tuple[str, str, str, str]] = []


# A perm_key every signed-in caller holds. Only for entities whose own list
# endpoint is open to any signed-in user — the Vendors list and the Parts
# Catalog (api/v1/vendors.py, parts.py read with no permission check) — so the
# Assistant shows exactly what the page already shows.
SIGNED_IN = "signed_in"


def may_view(entity: "Entity", perms: dict) -> bool:
    """Does this caller hold any of the entity's keys?

    ANY rather than ALL: the keys on an entity are alternative routes to the
    same data, not a set of requirements.
    """
    return any(k == SIGNED_IN or perms.get(k, False) for k in entity.perm_key)


class OntologyError(Exception):
    """The ontology file disagrees with the code. Raised at import time."""


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise OntologyError(msg)


def _build_entity(name: str, spec: dict, models: dict[str, type],
                  scopes: dict[str, Callable]) -> Entity:
    where = f"entity '{name}'"

    model_name = spec.get("model")
    table_name = spec.get("table")
    _require(bool(model_name) != bool(table_name),
             f"{where}: name exactly one of model (a class this service owns) "
             f"or table (one it reads but does not own)")
    if model_name:
        _require(model_name in models,
                 f"{where}: unknown model {model_name!r}; known: {sorted(models)}")
        model = models[model_name]
    else:
        model = _model_for_table(table_name, spec.get("fields") or {}, where)
        model_name = table_name

    scope_name = spec.get("scope")
    _require(scope_name in scopes,
             f"{where}: unknown scope {scope_name!r}; known: {sorted(scopes)}")

    raw_perm = spec.get("perm_key")
    _require(bool(raw_perm), f"{where}: perm_key is required")
    perm_keys = ((raw_perm,) if isinstance(raw_perm, str) else tuple(raw_perm))
    _require(all(isinstance(k, str) and k for k in perm_keys),
             f"{where}: perm_key must be a name or a list of names")
    _require(bool(spec.get("label")), f"{where}: label is required")

    fields: dict[str, Field] = {}
    for fname, fspec in (spec.get("fields") or {}).items():
        # Built into the mapped class (a scope needs the column) but never
        # offered to the planner and never returned. These are join keys —
        # `run_id` on a planning table — which mean nothing to whoever is asking
        # and would only spend tokens in the schema block.
        if fspec.get("internal"):
            continue
        kind = fspec.get("kind")
        _require(kind in _KINDS, f"{where}.{fname}: unknown kind {kind!r}")
        _require(bool(fspec.get("label")), f"{where}.{fname}: label is required")
        # The check that matters: a registered column the model does not have
        # would otherwise fail at query time, for whoever happened to ask first.
        # For a `table` entity this is trivially true — the class was built from
        # this very list — so the equivalent guarantee comes from
        # test_ontology_matches_the_database, which compares it to the real one.
        _require(hasattr(model, fname),
                 f"{where}.{fname}: {model_name} has no such column")
        if kind == ENUM:
            _require(bool(fspec.get("values")),
                     f"{where}.{fname}: enum needs values")
        raw_labels = fspec.get("value_labels") or {}
        _require(isinstance(raw_labels, dict),
                 f"{where}.{fname}: value_labels must be a mapping")
        _require(all(not isinstance(v, dict) or v.get("label")
                     for v in raw_labels.values()),
                 f"{where}.{fname}: a value_labels entry written as a mapping needs a label")
        raw_listed = fspec.get("when_listed")
        _require(raw_listed is None or (
                     isinstance(raw_listed, dict)
                     and all(raw_listed.get(k) for k in ("rule", "note", "zh"))),
                 f"{where}.{fname}: when_listed needs rule, note and zh")
        _require(not fspec.get("scheduled") or kind in (DATE, DATETIME),
                 f"{where}.{fname}: scheduled is for a date field")
        doc_number = fspec.get("doc_number")
        _require(doc_number is None or doc_number in doc_numbers.PREFIXES,
                 f"{where}.{fname}: doc_number {doc_number!r} is not one of "
                 f"{doc_numbers.PREFIXES}")
        fields[fname] = Field(
            kind=kind, label=fspec["label"],
            values=tuple(fspec.get("values") or ()),
            enumerate_values=bool(fspec.get("enumerate")),
            value_labels=tuple(
                (str(k), str(v["label"] if isinstance(v, dict) else v))
                for k, v in raw_labels.items()),
            value_notes=tuple(
                (str(k), " ".join(str(v["note"]).split()))
                for k, v in raw_labels.items() if isinstance(v, dict) and v.get("note")),
            is_expression=bool(fspec.get("expr")),
            doc_number=doc_number,
            when_listed=((raw_listed["rule"], " ".join(str(raw_listed["note"]).split()),
                          str(raw_listed["zh"]).strip()) if raw_listed else None),
            scheduled=bool(fspec.get("scheduled")),
            short=fspec.get("short"), zh=fspec.get("zh"),
        )
    _require(bool(fields), f"{where}: needs at least one field")

    links_spec = spec.get("links") or {}

    date_field = spec.get("date_field")
    # May reach through one link: "voucher.voucher_date". A line item usually
    # carries no date of its own that means anything — journal_voucher_lines has
    # only its row-insert stamp, which on migrated data is the day of the
    # migration and nothing else. Every row of it reads 2026, so every question
    # about 2020-2025 came back empty, and the reply said there were no postings.
    # _apply_period already resolves dotted names and joins; this only had to
    # stop refusing them.
    if date_field and "." in str(date_field):
        link_name, _, far_field = str(date_field).partition(".")
        _require(link_name in links_spec,
                 f"{where}: date_field {date_field!r} goes through link "
                 f"{link_name!r}, which is not declared")
        _require(links_spec[link_name].get("cardinality") == "many_to_one",
                 f"{where}: date_field {date_field!r} goes through a "
                 f"one_to_many link, which would multiply rows")
        _deferred_axis_checks.append((name, links_spec[link_name]["target"],
                                      far_field, date_field))
    else:
        _require(date_field in fields,
                 f"{where}: date_field {date_field!r} is not a declared field")
    # The default time axis must be a column every row actually has. A nullable
    # one silently drops rows from every "last N months" question, and the
    # answer still looks plausible — PO shipped with date_field: placed_at,
    # which is NULL on 97% of rows because orders mirrored from NC were never
    # placed through EPMS. Nobody would have noticed from the replies.
    _col = getattr(model, date_field) if "." not in str(date_field) else None
    _column_obj = (getattr(getattr(_col, "property", None), "columns", [None])[0]
                   if _col is not None else None)
    # Only meaningful for a class this service owns. A `table` entity's columns
    # are all declared nullable because the ontology does not know the real
    # constraint — asking for an acknowledgement on every one of them would turn
    # a real warning into boilerplate. test_ontology_matches_the_database reads
    # the actual is_nullable instead.
    if spec.get("table"):
        _column_obj = None
    if _column_obj is not None and _column_obj.nullable:
        # Not forbidden outright — sometimes the nullable column is genuinely the
        # better axis (a receipt date beats a row-creation date) and is populated
        # in practice. But it has to be acknowledged in writing, with the numbers
        # that justify it, rather than chosen by accident.
        _require(
            spec.get("date_field_nullable_ok") is True,
            f"{where}: date_field {date_field!r} is nullable, so rows without it "
            f"vanish from every period query. If it is populated in practice, set "
            f"date_field_nullable_ok: true and record the coverage next to it; "
            f"otherwise pick a column that is always set."
        )

    df = spec.get("default_filter")
    _default_filter: tuple[str, object] | None = None
    _df_note = ""
    _df_stand_down: tuple[str, ...] = ()
    if df:
        _require(isinstance(df, dict) and "field" in df and "value" in df,
                 f"{where}.default_filter: needs field and value")
        _require(bool(df.get("note")),
                 f"{where}.default_filter: needs a note — it changes what a "
                 f"query means, so the reply has to be able to say so")
        _default_filter = (df["field"], df["value"])
        _df_note = df["note"]
        _df_stand_down = tuple(df.get("stand_down_on") or ())

    ax = spec.get("amount_excludes")
    _amount_excludes = None
    if ax:
        _require(bool(ax.get("field")) and bool(ax.get("values")) and bool(ax.get("note")),
                 f"{where}.amount_excludes: needs field, values and note")
        _amount_excludes = (ax["field"], tuple(ax["values"]), ax["note"])

    metrics: dict[str, Metric] = {}
    for mname, mspec in (spec.get("metrics") or {}).items():
        fn = mspec.get("fn")
        _require(fn in _AGG_FNS, f"{where}.metrics.{mname}: unknown fn {fn!r}")
        target = mspec.get("field")
        _require(target == "*" or target in fields,
                 f"{where}.metrics.{mname}: field {target!r} is not declared")
        currency = mspec.get("currency")
        if currency:
            head = currency.split(".")[0]
            _require(currency in fields or (
                "." in currency and head in (spec.get("links") or {})
                and (spec["links"][head].get("cardinality") == "many_to_one")),
                f"{where}.metrics.{mname}: currency {currency!r} is neither a "
                f"declared field nor a many-to-one link path")
        metrics[mname] = Metric(fn=fn, field=target, label=mspec.get("label", mname),
                                currency=currency, zh=mspec.get("zh"))

    links: dict[str, Link] = {}
    for lname, lspec in (spec.get("links") or {}).items():
        card = lspec.get("cardinality")
        _require(card in _CARDINALITIES,
                 f"{where}.links.{lname}: unknown cardinality {card!r}")
        _require(hasattr(model, lspec.get("local", "")),
                 f"{where}.links.{lname}: {model_name} has no column "
                 f"{lspec.get('local')!r}")
        links[lname] = Link(name=lname, target=lspec["target"], cardinality=card,
                            local=lspec["local"], remote=lspec["remote"],
                            label=lspec.get("label", lname), open=lspec.get("open") is True)

    return Entity(
        name=name, model=model, label=spec["label"], perm_key=perm_keys,
        apply_scope=scopes[scope_name], date_field=date_field,
        fields=fields, metrics=metrics, links=links,
        nullable_axis_ok=spec.get("date_field_nullable_ok") is True,
        default_filter=_default_filter, default_filter_note=_df_note,
        default_filter_stand_down=_df_stand_down,
        amount_excludes=_amount_excludes,
        hidden_in_apps=tuple(spec.get("hidden_in_apps") or ()),
    )


def build(paths: Path | tuple[Path, ...], models: dict[str, type],
          scopes: dict[str, Callable]) -> dict[str, Entity]:
    """Build the entities declared in `paths` against this service's models
    (class name -> ORM class) and row scopes (scope name -> callable)."""
    if isinstance(paths, Path):
        paths = (paths,)

    specs: dict[str, dict] = {}
    for path in paths:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        _require(raw.get("version") == 1,
                 f"{path.name}: unsupported version {raw.get('version')!r}")
        part = raw.get("entities") or {}
        _require(bool(part), f"{path.name}: no entities declared")
        # A name defined twice would have one silently win depending on file
        # order, and the loser's traps would go with it.
        clash = set(part) & set(specs)
        _require(not clash, f"{path.name}: redefines {sorted(clash)}")
        specs.update(part)

    entities = {name: _build_entity(name, spec, models, scopes) for name, spec in specs.items()}

    # Cross-entity checks, once every entity exists.
    while _deferred_axis_checks:
        owner, target, far_field, spelled = _deferred_axis_checks.pop()
        _require(target in entities,
                 f"entity '{owner}': date_field {spelled!r} targets unknown "
                 f"entity {target!r}")
        far = entities[target].fields.get(far_field)
        _require(far is not None,
                 f"entity '{owner}': date_field {spelled!r} — {target} has no "
                 f"field {far_field!r}")
        _require(far.kind in (DATE, DATETIME),
                 f"entity '{owner}': date_field {spelled!r} is {far.kind!r}, "
                 f"not a date")

    for entity in entities.values():
        for link in entity.links.values():
            _require(link.target in entities,
                     f"entity '{entity.name}'.links.{link.name}: unknown target "
                     f"{link.target!r}")
            target_model = entities[link.target].model
            _require(hasattr(target_model, link.remote),
                     f"entity '{entity.name}'.links.{link.name}: "
                     f"{target_model.__name__} has no column {link.remote!r}")
    return entities

# The registry the engine reads. Filled by the hosting service at import time
# (install), always the SAME dict object, so `from ... import REGISTRY` taken
# before or after install sees the same entities.
REGISTRY: dict[str, Entity] = {}


def install(entities: dict[str, Entity]) -> dict[str, Entity]:
    REGISTRY.clear()
    REGISTRY.update(entities)
    return REGISTRY


def get_entity(name: str) -> Entity | None:
    return REGISTRY.get(name)
