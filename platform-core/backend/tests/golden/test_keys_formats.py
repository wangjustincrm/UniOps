"""PR 2: golden key and format samples, byte for byte, in Python and through PostgreSQL (DELIVERY_PLAN PR 2)."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text

from platform_core.data import NfcString
from platform_core.kernel import BusinessError
from platform_core.records import canonical_decimal, format_instant, key_text, parse_key_text

GOLDEN = json.loads((Path(__file__).parent / "keys_formats.json").read_text(encoding="utf-8"))
TYPES = {"int": int, "uuid": uuid.UUID, "str": str}


def _parts(case):
    return tuple(uuid.UUID(p) if t == "uuid" else p for t, p in zip(case["types"], case["parts"]))


@pytest.mark.parametrize("case", GOLDEN["keys"], ids=lambda c: c["text"])
def test_key_text_both_ways(case):
    parts, types = _parts(case), [TYPES[t] for t in case["types"]]
    assert key_text(parts if len(parts) > 1 else parts[0]) == case["text"]
    assert parse_key_text(case["text"], types) == parts


@pytest.mark.parametrize("case", GOLDEN["key_text_invalid"], ids=lambda c: c["text"])
def test_key_text_refused(case):
    with pytest.raises(BusinessError, match="field.invalid"):
        parse_key_text(case["text"], [TYPES[t] for t in case["types"]])


def test_key_text_refuses_bool_float_none():
    for bad in (True, 1.5, None):
        with pytest.raises(TypeError):
            key_text(bad)


@pytest.mark.parametrize("case", GOLDEN["nfc"], ids=lambda c: c["stored"])
def test_nfc_on_write(case):
    assert NfcString(10).process_bind_param(case["input"], None) == case["stored"]


@pytest.mark.parametrize("case", GOLDEN["instants"], ids=lambda c: c["text"])
def test_instant_text(case):
    assert format_instant(datetime.fromisoformat(case["input"])) == case["text"]


def test_naive_instant_refused():
    with pytest.raises(TypeError):
        format_instant(datetime(2026, 12, 8, 12, 0))


@pytest.mark.parametrize("case", GOLDEN["decimals"], ids=lambda c: c["input"])
def test_decimal_text(case):
    assert canonical_decimal(Decimal(case["input"])) == case["text"]


@pytest.mark.db
async def test_samples_survive_postgresql(engine):
    """The same samples after a round trip through the database types the platform uses."""
    async with engine.connect() as conn:
        for case in GOLDEN["instants"]:
            value = (await conn.execute(text("SELECT CAST(:v AS timestamptz)"), {"v": datetime.fromisoformat(case["input"])})).scalar_one()
            assert format_instant(value) == case["text"]
        for case in [c for c in GOLDEN["keys"] if c["types"] == ["uuid"]]:
            value = (await conn.execute(text("SELECT CAST(:v AS uuid)"), {"v": uuid.UUID(case["parts"][0])})).scalar_one()
            assert key_text(value) == case["text"]
        for case in GOLDEN["decimals"]:
            value = (await conn.execute(text("SELECT CAST(:v AS numeric)"), {"v": Decimal(case["input"])})).scalar_one()
            assert canonical_decimal(value) == case["text"]
        for case in GOLDEN["nfc"]:
            stored = NfcString(10).process_bind_param(case["input"], None)
            ok = (await conn.execute(text("SELECT CAST(:v AS text) IS NFC NORMALIZED"), {"v": stored})).scalar_one()
            assert ok is True
