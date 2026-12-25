"""The key sources' SQL (D7, 12-25): access.py builds its three texts from one function instead of upgrade.py editing
the SQL as text. Pinned byte for byte to the texts as they were before (e869ef9e8), so the three can't drift apart or
change quietly: a deliberate change to the SQL updates these hashes in the same commit, after checking the lockout
and unheld tests still mean what they say."""
import hashlib

from uniops_base.identity import access, lockout, upgrade

PINNED = {
    "KEY_SOURCES": "d278f83474e21611030a5cae28000b87ce45f07b2dad7e498eb10e0f34ac19f0",
    "KEY_SOURCES_ANY_STATE": "73a3feef4d93eb4237f1eb9d29d2b9a22c14c6ef004fdd51bc6553762d417cae",
    "HELD_BY_SOMEONE": "730c7d65ef2e29c53674d867a0319abec9abf9e73d48486eb71dc01c5f45b9ab",
}


def sha(clause) -> str:
    return hashlib.sha256(clause.text.encode()).hexdigest()


def test_the_three_texts_are_byte_identical_to_before():
    assert {name: sha(getattr(access, name)) for name in PINNED} == PINNED


def test_they_differ_only_in_who_is_picked():
    one, any_state = access.KEY_SOURCES.text, access.KEY_SOURCES_ANY_STATE.text
    held = access.HELD_BY_SOMEONE.text
    assert one.count("WHERE u.user_id = :uid AND u.active\n") == 3
    assert any_state == one.replace("WHERE u.user_id = :uid AND u.active\n", "WHERE u.user_id = :uid\n")
    assert held == "SELECT DISTINCT key FROM (" + one.replace("WHERE u.user_id = :uid AND u.active\n",
                                                              "WHERE u.active\n") + ") s"
    assert ":uid" not in held


def test_upgrade_and_the_lockout_guard_read_the_one_held_query():
    assert upgrade.HELD_BY_SOMEONE is access.HELD_BY_SOMEONE
    assert lockout.held_by_someone is upgrade.held_by_someone
