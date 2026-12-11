"""make_base, NAMING, the data Base's class hook, and engine helpers (M1 §2.4; CORE_DESIGN §4.2)."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any, TypeVar

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, MetaData, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, mapped_column
from sqlalchemy.orm import relationship as _relationship
from sqlalchemy.orm.properties import MappedColumn

from platform_core.kernel import bound_args
from platform_core.records import FieldKind, collect_record_spec

from .columns import LiveUnique, RefColumn
from .entity import Composite, Entity, SoftDelete
from .keys import JS_MAX, key_column, ref_type_for
from .lifecycle import Deactivatable

NAMING = {
    "pk": "pk_%(table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
}
SCHEMA_RE = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
RESERVED_SCHEMAS = frozenset({"platform", "public", "information_schema"})
KEY_TYPES = (int, uuid.UUID, str)


class DefinitionError(TypeError):
    """Every problem of one class definition, each "<code>: <where>"."""

    def __init__(self, problems: list[str]):
        self.problems = tuple(problems)
        super().__init__("; ".join(self.problems))


def make_base(schema: str) -> type[DeclarativeBase]:
    """One Base per module, bound to the module's schema (DSC §1.15). datetime → timestamptz, int → bigint."""
    if not isinstance(schema, str) or not SCHEMA_RE.match(schema):
        raise ValueError(f"base.schema_invalid: {schema!r}")
    if schema in RESERVED_SCHEMAS or schema.startswith("pg_"):
        raise ValueError(f"base.schema_reserved: {schema!r}")
    return make_library_base(schema)


def make_library_base(schema: str | None) -> type[DeclarativeBase]:
    """For the library only, never for a business module: the platform's own bases (schema ``platform``).
    ``None`` only for the M0 evidence tables until PR 3a moves them, and for the test spike tables."""

    class Base(DeclarativeBase):
        metadata = MetaData(schema=schema, naming_convention=NAMING)
        type_annotation_map = {datetime: DateTime(timezone=True), int: BigInteger}

        def __init_subclass__(cls, **kw: Any) -> None:
            key_wire = kw.pop("key_wire", "number")
            record_kw: dict[str, Any] = {}
            if "kind" in kw or "record_type" in kw:
                record_kw, kw = kw, {}
            concrete = "__tablename__" in cls.__dict__
            if concrete:
                _before_mapping(cls, Base, key_wire, record_kw)
            super().__init_subclass__(**kw)
            if concrete:
                _after_mapping(cls, Base, record_kw)

    Base.__platform_schema__ = schema  # type: ignore[attr-defined]
    Base.__base_records__ = {}  # type: ignore[attr-defined]  # record type key → class, per Base
    return Base


def _key_type(cls: type) -> Any:
    args = bound_args(cls, Entity)
    return args[0] if args else None


def _declared_pks(cls: type) -> list[str]:
    names: list[str] = []
    for klass in cls.__mro__:
        for name, value in vars(klass).items():
            if isinstance(value, MappedColumn) and value.column.primary_key and name not in names:
                names.append(name)
    return names


def _before_mapping(cls: type, base: Any, key_wire: str, record_kw: dict[str, Any]) -> None:
    problems: list[str] = []
    where = cls.__name__
    own_key: Any = None
    if issubclass(cls, Entity):
        own_key = _key_type(cls)
        declared = _declared_pks(cls)
        if getattr(cls, "__partitioned__", False):
            pass
        elif isinstance(own_key, TypeVar):
            problems.append(f"entity.key_unbound: {where}")
        elif own_key is Composite:
            if not 2 <= len(declared) <= 4:
                problems.append(f"entity.composite_parts: {where} declares {len(declared)} key columns")
        elif own_key in KEY_TYPES:
            if len(declared) > 1:
                problems.append(f"entity.key_count: {where} declares {len(declared)} key columns for one key")
            elif not declared:
                cls.id = key_column(own_key, key_wire)  # type: ignore[attr-defined]
        else:
            problems.append(f"entity.key_type: {where} uses {own_key!r}")
        for klass in cls.__mro__:
            if klass is not Entity and "get_keys" in vars(klass):
                problems.append(f"entity.get_keys_override: {klass.__name__}")

    for name, value in list(vars(cls).items()):
        if isinstance(value, MappedColumn) and value.column.info.get("external") and \
                value.column.info["ref"].split(".")[0] == base.__platform_schema__:
            problems.append(f"ref.not_external: {where}.{name} → {value.column.info['ref']} (use ref_column)")
        if isinstance(value, RefColumn):
            col = _resolve_ref(cls, base, name, value, own_key, record_kw, problems)
            if col is not None:
                setattr(cls, name, col)

    args = vars(cls).get("__table_args__")
    if isinstance(args, tuple) and any(isinstance(a, LiveUnique) for a in args):
        cls.__table_args__ = tuple(_live_index(cls, a) if isinstance(a, LiveUnique) else a  # type: ignore[attr-defined]
                                   for a in args)
    if problems:
        raise DefinitionError(problems)


def _resolve_ref(cls: type, base: Any, name: str, ref: RefColumn, own_key: Any, record_kw: dict[str, Any],
                 problems: list[str]) -> Any:
    schema = base.__platform_schema__
    if ref.target == record_kw.get("record_type"):  # a reference to the same table (e.g. successor_id)
        table, key_type, pk = cls.__tablename__, own_key, "id"  # type: ignore[attr-defined]
        if key_type not in KEY_TYPES or _declared_pks(cls) != ["id"]:
            problems.append(f"ref.self_key: {cls.__name__}.{name} needs a generated single key")
            return None
        fullname = f"{schema}.{table}" if schema else table
    else:
        target = base.__base_records__.get(ref.target)
        if target is None:
            problems.append(f"ref.target_unknown: {cls.__name__}.{name} → {ref.target}")
            return None
        pks = list(target.__table__.primary_key.columns)
        if len(pks) != 1:
            problems.append(f"ref.target_composite: {cls.__name__}.{name} → {ref.target}")
            return None
        key_type, pk, fullname = _key_type(target), pks[0].name, target.__table__.fullname
    checks = ((("{c}_range", f"{{c}} BETWEEN 1 AND {JS_MAX}"),) if key_type is int else ())
    return mapped_column(ref_type_for(key_type), ForeignKey(f"{fullname}.{pk}", ondelete="CASCADE" if ref.root else "RESTRICT"),
                         nullable=ref.nullable, index=not ref.root,
                         info={"kind": FieldKind.REF, "ref": ref.target, "checks": checks})


def _live_index(cls: type, spec: LiveUnique) -> Index:
    parts = []
    if issubclass(cls, SoftDelete):
        parts.append("deleted_at IS NULL")
    if issubclass(cls, Deactivatable):
        parts.append("active")
    name = spec.name or f"uq_{cls.__tablename__}_{'_'.join(spec.columns)}"  # type: ignore[attr-defined]
    where = text(" AND ".join(parts)) if parts else None
    return Index(name, *spec.columns, unique=True, postgresql_where=where)


def _after_mapping(cls: type, base: Any, record_kw: dict[str, Any]) -> None:
    table = cls.__table__  # type: ignore[attr-defined]
    existing = {c.name for c in table.constraints if c.name}
    for column in list(table.columns):
        for name_tpl, sql_tpl in column.info.get("checks", ()):
            name = name_tpl.replace("{c}", column.name)
            if f"ck_{table.name}_{name}" in existing or name in existing:
                continue
            table.append_constraint(CheckConstraint(sql_tpl.replace("{c}", column.name), name=name))
    if issubclass(cls, Entity):
        cls.__key_fields__ = (("id",) if getattr(cls, "__partitioned__", False)  # type: ignore[attr-defined]
                              else tuple(c.key for c in table.primary_key.columns))
    if record_kw:
        collect_record_spec(cls, **record_kw)
        key = cls.__record_spec__["key"]  # type: ignore[attr-defined]
        if key in base.__base_records__:
            raise DefinitionError([f"registry.duplicate: {key}"])
        base.__base_records__[key] = cls


def relationship(*args: Any, lazy: str = "raise", **kw: Any) -> Any:
    """relationship() with lazy="raise" as the default: every load is explicit."""
    return _relationship(*args, lazy=lazy, **kw)


def make_engine(url: str, **kw: Any) -> AsyncEngine:
    """Every connection pins TimeZone=UTC."""
    connect_args = dict(kw.pop("connect_args", {}))
    settings = dict(connect_args.pop("server_settings", {}))
    settings["timezone"] = "UTC"
    connect_args["server_settings"] = settings
    return create_async_engine(url, connect_args=connect_args, **kw)


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker:
    return async_sessionmaker(engine, expire_on_commit=False)
