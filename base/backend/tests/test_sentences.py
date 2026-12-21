"""Rule words on the server (uniops_base/sentences.py) against the cases both renderers share (base/shared/
sentences.json; the web's twin is platform-ui/criteria/sentences.test.ts). scripts/test.sh mounts the folder at
/shared; from a checkout it is two levels up."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from uniops_base.sentences import (
    MODE_NOTE, condition_words, email_words, holders, notification_sentence, op_note, rule_sentence,
    value_words, variable_note,
)

_HERE = Path(__file__).resolve()
_FILE = next(p for p in (Path("/shared/sentences.json"), _HERE.parents[2] / "shared" / "sentences.json") if p.exists())
CASES = json.loads(_FILE.read_text(encoding="utf-8"))


def test_the_shared_file_has_cases_of_every_kind():
    assert len(CASES["conditions"]) >= 20 and len(CASES["rules"]) >= 6 and len(CASES["notes"]) >= 8
    assert len(CASES["notifications"]) >= 4


@pytest.mark.parametrize("case", CASES["conditions"], ids=lambda c: c["name"])
def test_a_condition_in_words(case):
    assert condition_words(case["node"], CASES["fields"][case["fields"]]) == case["words"]


@pytest.mark.parametrize("case", CASES["rules"], ids=lambda c: c["name"])
def test_a_rule_in_one_sentence(case):
    assert rule_sentence(case["parts"], CASES["fields"][case["fields"]]) == case["sentence"]


@pytest.mark.parametrize("case", CASES["notifications"], ids=lambda c: c["name"])
def test_a_notification_rule_in_one_sentence(case):
    fields = CASES["fields"][case["fields"]]
    assert notification_sentence(case["parts"], fields) == case["sentence"]


def test_who_an_e_mail_tells():
    assert email_words(["Ann", "Bo", "2 external addresses"]) == "e-mail Ann, Bo and 2 external addresses"
    assert email_words([]) == "e-mail nobody"


@pytest.mark.parametrize("case", CASES["notes"], ids=lambda c: c["note"] or "none")
def test_the_notes_under_the_choices(case):
    if "mode" in case:
        assert MODE_NOTE[case["mode"]] == case["note"]
    elif "var" in case:
        assert variable_note(case["var"]) == case["note"]
    else:
        assert op_note(case["op"], case["kind"]) == case["note"]


def test_holders_never_list_more_than_two_names():
    many = [f"Role {i}" for i in range(9)]
    assert holders(many) == "Role 0, Role 1 and 7 more"
    assert holders(many[:2]) == "Role 0 or Role 1" and holders([]) == "No role"
    assert holders(many, system=True) == "Only the system"


def test_values_as_the_web_writes_them():
    assert value_words({"kind": "number"}, 1000.0) == "1000"            # JavaScript's String(1000)
    assert value_words({"kind": "bool", "choices": []}, True) == "Yes"
    assert value_words({"kind": "number", "currency": "EUR"}, "x") == "x"  # not a number: as given
