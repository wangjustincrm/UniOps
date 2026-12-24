"""Sensitive fields (platform/sensitive.py): the masks, the JSON-only boundary of a masked read, an audit side masked by
its table, and the write rule (a mask sent back keeps the stored value; any other bullets are refused)."""
from types import SimpleNamespace

import pytest

from app.platform.errors import InvalidInput
from app.platform.sensitive import MaskedRead, declare, mask, mask_change, mask_paths, restore


class _Cols:
    def __init__(self, *names):
        self.columns = SimpleNamespace(keys=lambda: list(names))


class Person:  # a model as `declare` reads it: a table name and columns
    __tablename__ = "pt_people"
    __table__ = _Cols("email", "phone", "address", "notes", "nick")


declare(Person, {"email": "email", "phone": "phone", "address.phone": "phone", "notes": "free_text", "nick": "text"},
        reveal="pt.reveal")


class PersonRead(MaskedRead):
    masks = Person
    email: str
    phone: str | None = None
    address: dict | None = None
    notes: str | None = None
    nick: str | None = None


@pytest.mark.parametrize(("kind", "value", "masked"), [
    ("phone", "416-555-0177", "••• ••• 0177"),
    ("phone", "12345", "•••"),                               # too short to keep any digits
    ("email", "jane.doe@mail.example.com", "j•••@m•••.com"),
    ("email", "no-at-sign", "n•••"),
    ("text", "Jane Doe", "J••• D•••"),
    ("free_text", "PO 20261120, call 416 555 0177 or jane@x.com", "PO 20261120, call ••• ••• 0177 or j•••@x•••.com"),
    ("address", {"name": "Jane Doe", "city": "Toronto", "zip": "M5V 1A1", "phone": "4165550177"},
     {"name": "J••• D•••", "city": "Toronto", "zip": "M5V •••", "phone": "••• ••• 0177"}),
])
def test_each_kind_masks_and_a_mask_masks_to_itself(kind, value, masked):
    assert mask(kind, value) == masked
    assert mask(kind, masked) == masked  # idempotent: an answer re-validated and served again is the same
    assert mask(kind, None) is None and mask(kind, "") == ""


def test_a_masked_read_masks_its_json_and_never_what_the_server_reads():
    p = PersonRead(email="jane@x.com", phone="416-555-0177", address={"phone": "416-555-0177", "city": "Ajax"}, nick="Jo")
    assert p.model_dump()["email"] == "jane@x.com"  # python: the server's own use
    j = p.model_dump(mode="json")
    assert (j["email"], j["phone"], j["address"], j["nick"]) == ("j•••@x•••.com", "••• ••• 0177",
                                                                 {"phone": "••• ••• 0177", "city": "Ajax"}, "J•••")
    assert "416-555-0177" not in p.model_dump_json()


def test_an_audit_side_is_masked_by_its_table_and_another_table_is_left_alone():
    side = {"email": "jane@x.com", "address": {"phone": "4165550177", "city": "Ajax"}, "other": "x"}
    assert mask_change("pt_people", side) == {"email": "j•••@x•••.com", "address": {"phone": "••• ••• 0177", "city": "Ajax"},
                                              "other": "x"}
    assert mask_change("pt_unknown", side) == side
    assert mask_paths(side, {}) is side


def test_a_mask_sent_back_keeps_the_stored_value_and_other_bullets_are_refused():
    stored = SimpleNamespace(email="jane@x.com", phone="416-555-0177", address={"phone": "416-555-0177"},
                             notes="hi, call 416-555-0177 or jane@x.com", nick="Jo")
    back = {"email": "j•••@x•••.com", "phone": "••• ••• 0177", "address": {"phone": "••• ••• 0177", "city": "Ajax"},
            "notes": "hello, call ••• ••• 0177 or j•••@x•••.com", "nick": "Joe"}
    assert restore(Person, back, stored) == {"email": "jane@x.com", "phone": "416-555-0177",
                                             "address": {"phone": "416-555-0177", "city": "Ajax"},
                                             "notes": "hello, call 416-555-0177 or jane@x.com", "nick": "Joe"}
    assert restore(Person, {"phone": "905-555-0100"}, stored) == {"phone": "905-555-0100"}  # a new value is taken
    for bad, path in (({"phone": "••• ••• 9999"}, "phone"), ({"address": {"phone": "••• ••• 1111"}}, "address.phone"),
                      ({"notes": "call k•••@y•••.com"}, "notes")):
        with pytest.raises(InvalidInput) as e:
            restore(Person, bad, stored)
        assert e.value.code == "sensitive.masked_value" and e.value.details == {"field": path}
    with pytest.raises(InvalidInput):
        restore(Person, {"phone": "••• ••• 0177"})  # nothing stored: a mask can only be refused


def test_a_declaration_names_columns_and_known_kinds():
    with pytest.raises(TypeError, match="no column"):
        declare(type("Bad", (), {"__tablename__": "pt_bad", "__table__": _Cols("a")}), {"b": "phone"}, reveal="pt.reveal")
    with pytest.raises(TypeError, match="kind"):
        declare(type("Bad2", (), {"__tablename__": "pt_bad2", "__table__": _Cols("a")}), {"a": "secret"}, reveal="pt.reveal")


@pytest.mark.parametrize(("kind", "stored", "masked"), [
    ("phone", "•555-123-4567", "••• ••• 4567"),          # a bullet in outside data is not a mask
    ("email", "•jane@x.com", "••••@x•••.com"),
    ("text", "J•ne Doe", "J••• D•••"),
    ("free_text", "call •555-123-4567 today", "call •••• ••• 4567 today"),
])
def test_a_stored_value_with_a_bullet_is_masked_all_the_same(kind, stored, masked):
    assert mask(kind, stored) == masked and "555-123" not in str(mask(kind, stored))
    assert mask(kind, masked) == masked


def test_a_seven_digit_local_number_in_free_text_stays_as_written_dates_too():
    # documented: a phone in words has 10 digits at least (else dates and amounts would be masked)
    assert mask("free_text", "call 555-1234 on 2026-11-20") == "call 555-1234 on 2026-11-20"


@pytest.mark.parametrize(("text", "masked"), [
    ("Ph4165551234", "Ph••• ••• 1234"),                     # a letter may touch it
    ("4165551234ext 12", "••• ••• 1234ext 12"),
    ("416/555/0177", "••• ••• 0177"),                       # slashes
    ("416–555–0177 or 416—555—0177", "••• ••• 0177 or ••• ••• 0177"),  # en / em dashes
    ("2026-11-20 416-555-0177", "2026-11-20 ••• ••• 0177"),  # a date beside it stays, the phone does not
    ("from 2026/11/20 – 2026/12/01", "from 2026/11/20 – 2026/12/01"),  # dates (and a range of them) are no phone
    ("12/01/2026", "12/01/2026"),
])
def test_free_text_finds_phones_with_any_separator_and_never_a_date(text, masked):
    assert mask("free_text", text) == masked


def test_a_written_bullet_is_text_and_only_a_mask_the_stored_value_did_not_have_is_refused():
    listed = "• side door\n• after 5 pm"
    assert restore(Person, {"notes": listed}) == {"notes": listed}  # a new record: bullets are text
    stored = SimpleNamespace(notes="• side door, call 416-555-0177", nick="J•", email="jane@x.com", phone=None, address=None)
    assert restore(Person, {"notes": "• side door, call 416-555-0177"}, stored)["notes"] == stored.notes  # saved back as is
    assert restore(Person, {"notes": "• side door, call ••• ••• 0177!"}, stored)["notes"] == "• side door, call 416-555-0177!"
    assert restore(Person, {"nick": "J•"}, stored) == {"nick": "J•"} and restore(Person, {"nick": "K•x"}, stored) == {"nick": "K•x"}
    with pytest.raises(InvalidInput):
        restore(Person, {"notes": "• side door, call ••• ••• 9999"}, stored)  # a mask it never had
    with pytest.raises(InvalidInput):
        restore(Person, {"notes": "write to j•••@x•••.com"})  # nothing stored: a mask can only be refused
