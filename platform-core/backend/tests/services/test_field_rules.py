"""What a service may not declare, refused when its class is defined (CORE §4.4 Field policy, contract §6.4–§6.6):
searching, sorting or filtering by a personal field, a masked member that cannot be null, an operator the field's
kind cannot take, a computed field in a write DTO. Each refusal has its admission beside it."""

from __future__ import annotations

import types
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Mapped

from platform_core.data import AuditedAggregateRoot, classified, computed, make_base, text_column
from platform_core.query import QuerySpecIn
from platform_core.records import FieldKind, RecordKind, WireIn
from platform_core.services import AuditedEntityDto, CrudAppService, HasVersionDto, ReadOnlyAppService

Base = make_base("rules_test")


class Person(AuditedAggregateRoot[UUID], Base, record_type="rules_test.person", kind=RecordKind.MASTER, read="x.read",
             write="x.write"):
    __tablename__ = "rules_test_person"
    name: Mapped[str | None] = text_column(40)
    email: Mapped[str | None] = classified(text_column(80), "PERSONAL", reveal="x.read")


computed(Person, "name_length", select(func.length(Person.name)).scalar_subquery(), kind=FieldKind.INT)


class PersonDto(AuditedEntityDto[UUID], HasVersionDto):
    name: str | None = None
    email: str | None = None
    name_length: int | None = None


class StrictDto(AuditedEntityDto[UUID], HasVersionDto):
    email: str  # cannot carry the masked null


def make(base, attrs):
    return types.new_class("S", (base,), exec_body=lambda ns: ns.update(attrs))


def service(dto=PersonDto, **attrs):
    return make(ReadOnlyAppService[Person, dto, dto, UUID, QuerySpecIn], {"get_policy_name": "x.read", **attrs})


def test_the_rules_admit_a_correct_service():
    s = service(searchable=("name",), sortable=("name", "name_length"),
                filterable={"name_length": ("between", ">="), "name": ("=", "<")})
    assert s.masked_fields == {"email": "x.read"}


@pytest.mark.parametrize(("attrs", "code"), [
    ({"searchable": ("email",)}, "field.search_sensitive"),
    ({"sortable": ("email",)}, "query.sensitive_in_url"),
    ({"filterable": {"email": ("=",)}}, "query.sensitive_in_url"),
    ({"default_sort": (("email", False),)}, "query.sensitive_in_url"),
    ({"filterable": {"created_at": ("in",)}}, "query.op_not_for_kind"),
    ({"filterable": {"name_length": ("in",)}}, "query.op_not_for_kind"),
])
def test_what_would_leak_or_cannot_work_is_refused(attrs, code):
    with pytest.raises(TypeError, match=code):
        service(**attrs)


def test_a_masked_member_must_be_nullable():
    with pytest.raises(TypeError, match="dto.masked_not_nullable"):
        service(StrictDto)


def test_a_computed_field_is_never_written():
    class In(WireIn):
        name_length: int | None = None

    class Good(WireIn):
        name: str | None = None

    def crud(create):
        return make(CrudAppService[Person, PersonDto, PersonDto, UUID, QuerySpecIn, create, Good],
                    {"get_policy_name": "x.read", "create_policy_name": "x.write", "update_policy_name": "x.write"})
    crud(Good)  # the admission
    with pytest.raises(TypeError, match="field.computed_not_writable"):
        crud(In)


def test_a_classified_column_needs_a_known_sensitivity():
    with pytest.raises(TypeError, match="field.sensitivity_invalid"):
        classified(text_column(10), "NORMAL", reveal=None)
