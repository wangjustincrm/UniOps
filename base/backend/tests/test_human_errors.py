"""UX round 4 H2: a validation error in people's words, by the field's label (uniops_base.human_errors)."""
from typing import Annotated

import pytest
from pydantic import BaseModel, Field, StringConstraints, ValidationError

from uniops_base.human_errors import human_errors

Email = Annotated[str, StringConstraints(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=20),
                  Field(examples=["name@company.com"], json_schema_extra={"what": "address"})]


class Row(BaseModel):
    name: str
    email: Email
    credit_limit: int | None = None
    plain: Annotated[str, StringConstraints(pattern=r"^\d+$")] = "1"


def _words(data: dict) -> list[tuple[str | None, str]]:
    with pytest.raises(ValidationError) as e:
        Row.model_validate(data)
    return human_errors(e.value, (Row,), {"name": "Name", "email": "Email", "credit_limit": "Credit limit"})


def test_missing_invalid_and_too_long_say_the_label_and_never_pydantic_s_text():
    said = _words({"name": None, "email": "nope", "credit_limit": "lots", "plain": "x"})
    assert said == [("name", "Name is missing"), ("email", "Email is not a valid address (name@company.com)"),
                    ("credit_limit", "Credit limit is not a number"), ("plain", "Plain is not valid")]
    assert _words({"name": "A", "email": "a" * 15 + "@b.com"}) == [
        ("email", "Email is too long (at most 20 characters)")]
    assert all("Input should" not in m and "pattern" not in m for _, m in said)                # deny


def test_a_valid_row_has_nothing_to_say():
    assert Row.model_validate({"name": "A", "email": "a@b.co"}).name == "A"                    # admit
