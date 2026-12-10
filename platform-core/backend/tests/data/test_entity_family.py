"""PR 2: Entity[TKey], the audited family, generated CHECKs, ref_column and live_unique (M1 §2.4, §2.5)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Uuid, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.data import (JS_MAX, AuditedAggregateRoot, Composite, Deactivatable, DefinitionError, Entity,
                                FullAuditedAggregateRoot, HasCreationTime, code_column, live_unique, make_base,
                                external_ref_column, ref_column, text_column)
from platform_core.kernel import Actor
from platform_core.records import RecordKind

from ..conftest import make_ctx
from ..models import SpikeDoc


def checks(model: type) -> dict[str, str]:
    from sqlalchemy import CheckConstraint
    return {c.name: str(c.sqltext) for c in model.__table__.constraints if isinstance(c, CheckConstraint)}


def test_generated_key_columns_follow_tkey():
    Base = make_base("fam")

    class U(HasCreationTime, Entity[uuid.UUID], Base):
        __tablename__ = "fam_u"

    class I(HasCreationTime, Entity[int], Base):
        __tablename__ = "fam_i"

    class S(Entity[str], Base):
        __tablename__ = "fam_s"

    assert isinstance(U.__table__.c.id.type, Uuid) and U.__table__.c.id.default is not None
    assert U.__table__.c.id.server_default is None  # Python uuid7, no server default (M1 KEY_COLUMNS)
    ident = I.__table__.c.id.identity
    assert (ident.start, ident.increment, ident.maxvalue, ident.cycle) == (1, 1, JS_MAX, False)
    assert checks(I)["ck_fam_i_id_range"] == f"id BETWEEN 1 AND {JS_MAX}"
    assert S.__table__.c.id.type.collation == "C" and "ck_fam_s_id_nfc" in checks(S)
    assert U.__key_fields__ == I.__key_fields__ == ("id",)
    assert list(U.__table__.c.keys())[0] == "id"  # sort_order -100


def test_get_keys_is_final_and_follows_pk_order():
    Base = make_base("fam")

    class C(Entity[Composite], Base):
        __tablename__ = "fam_c"
        b: Mapped[int] = mapped_column(primary_key=True)
        a: Mapped[int] = mapped_column(primary_key=True)

    assert C(a=1, b=2).get_keys() == (2, 1)
    with pytest.raises(DefinitionError, match="entity.get_keys_override"):
        class Bad(Entity[int], Base):
            __tablename__ = "fam_bad"

            def get_keys(self):  # type: ignore[misc]
                return ()


def test_definition_problems_are_reported():
    Base = make_base("fam")
    with pytest.raises(DefinitionError, match="entity.composite_parts"):
        class C1(Entity[Composite], Base):
            __tablename__ = "fam_c1"
            a: Mapped[int] = mapped_column(primary_key=True)
    with pytest.raises(DefinitionError, match="entity.key_type"):
        class F(Entity[float], Base):
            __tablename__ = "fam_f"
    with pytest.raises(DefinitionError, match="ref.target_unknown"):
        class R(Entity[int], Base):
            __tablename__ = "fam_r"
            other_id: Mapped[int] = ref_column("fam.nothing")


def test_mixin_checks_and_no_name_columns():
    Base = make_base("fam")

    class D(FullAuditedAggregateRoot[uuid.UUID], Deactivatable, Base,
            record_type="fam.d", kind=RecordKind.MASTER, read="fam.read", title_field="name"):
        __tablename__ = "fam_d"
        name: Mapped[str] = text_column(50, nullable=False)

    names = set(checks(D))
    assert {"ck_fam_d_created_by_kind", "ck_fam_d_updated_by_kind", "ck_fam_d_deleted_by_kind",
            "ck_fam_d_deactivated_by_kind", "ck_fam_d_deactivation", "ck_fam_d_version_positive"} <= names
    assert not [c for c in D.__table__.c.keys() if c.endswith("_name")]  # DSC §1.4: no stored actor names
    assert D.__table__.c.version.server_default.arg.text == "1"
    assert D.__record_spec__["key"] == "fam.d" and Base.__base_records__["fam.d"] is D


def test_code_ref_and_live_unique():
    Base = make_base("fam")

    class K(AuditedAggregateRoot[uuid.UUID], Deactivatable, Base,
            record_type="fam.k", kind=RecordKind.MASTER, read="fam.read", title_field="code"):
        __tablename__ = "fam_k"
        __table_args__ = (live_unique("code", name="uq_fam_k_code"),)
        code: Mapped[str] = code_column(64, nullable=False)
        successor_id: Mapped[uuid.UUID | None] = ref_column("fam.k", nullable=True)

    class L(HasCreationTime, Entity[int], Base):
        __tablename__ = "fam_l"
        k_id: Mapped[uuid.UUID] = ref_column("fam.k")

    code = K.__table__.c.code
    assert code.type.length == 64 and code.type.collation == "C"
    assert checks(K)["ck_fam_k_code_pattern"] == "code ~ '^[A-Za-z0-9_.:-]+$'"
    assert checks(K)["ck_fam_k_code_nfc"] == "code IS NFC NORMALIZED"
    (fk,) = K.__table__.c.successor_id.foreign_keys
    assert fk.target_fullname == "fam.fam_k.id" and fk.ondelete == "RESTRICT"
    assert isinstance(K.__table__.c.successor_id.type, Uuid) and K.__table__.c.successor_id.index
    (fk2,) = L.__table__.c.k_id.foreign_keys
    assert fk2.target_fullname == "fam.fam_k.id" and not L.__table__.c.k_id.nullable
    (ix,) = [i for i in K.__table__.indexes if i.name == "uq_fam_k_code"]
    assert ix.unique and str(ix.dialect_options["postgresql"]["where"]) == "active"


def test_a_reference_to_another_module_is_its_key_without_an_fk():
    Base = make_base("fam")

    class M(Entity[int], Base):
        __tablename__ = "fam_m"
        a_id: Mapped[uuid.UUID] = external_ref_column("other.a", uuid.UUID)
        b_id: Mapped[int | None] = external_ref_column("other.b", int, nullable=True, index=False)

    a, b = M.__table__.c.a_id, M.__table__.c.b_id
    assert not M.__table__.foreign_keys and isinstance(a.type, Uuid)
    assert (a.nullable, a.index, b.nullable, b.index) == (False, True, True, False)
    assert a.info["kind"] == "REF" and a.info["ref"] == "other.a" and "ck_fam_m_b_id_range" in checks(M)
    with pytest.raises(DefinitionError, match="ref.not_external"):  # inside one module the database checks it
        class N(Entity[int], Base):
            __tablename__ = "fam_n"
            m_id: Mapped[int] = external_ref_column("fam.m", int)


def test_live_unique_on_soft_delete_and_deactivatable():
    Base = make_base("fam")

    class Z(FullAuditedAggregateRoot[uuid.UUID], Deactivatable, Base):
        __tablename__ = "fam_z"
        __table_args__ = (live_unique("code"),)
        code: Mapped[str] = code_column(nullable=False)

    (ix,) = [i for i in Z.__table__.indexes if i.unique]
    assert ix.name == "uq_fam_z_code"
    assert str(ix.dialect_options["postgresql"]["where"]) == "deleted_at IS NULL AND active"


@pytest.mark.db
async def test_deactivation_check_is_enforced_by_the_database(factory, engine):
    async with factory(make_ctx()) as uow:
        uow.session.add(SpikeDoc(id=1, unit_id=1, title="x"))
        await uow.commit()
    async with engine.begin() as conn:
        with pytest.raises(IntegrityError, match="ck_spike_doc_deactivation"):
            await conn.execute(text("UPDATE spike_doc SET active = false WHERE id = 1"))


@pytest.mark.db
async def test_system_actor_stamps_kind_and_no_id(factory, fixed_ctx):
    from dataclasses import replace
    ctx = replace(fixed_ctx, actor=Actor.system("seed"))
    async with factory(ctx) as uow:
        uow.session.add_all([SpikeDoc(id=1, unit_id=1, title="a"), SpikeDoc(id=2, unit_id=1, title="b")])
        await uow.commit()
    async with factory(make_ctx()) as uow:
        docs = (await uow.session.scalars(select(SpikeDoc).order_by(SpikeDoc.id))).all()
        assert [(d.created_by, d.created_by_kind) for d in docs] == [(None, "system")] * 2
        assert {d.created_at for d in docs} == {fixed_ctx.clock.now()}  # one instant per UoW
