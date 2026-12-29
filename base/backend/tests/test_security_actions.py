"""The security log's actions (audit_log.SECURITY_ACTIONS): one list, value -> label, that the Security tab's filter
and names come from (/audit-security/meta `enum_labels`). Every event the code sends is in it, and its line
(security_log.describe) says "refused:" only when it is a refusal (#14's access events once all read "refused: …")."""
from __future__ import annotations

import pathlib
import re

from uniops_base.audit_log import SECURITY_ACTIONS
from uniops_base.security import SecurityEvent
from uniops_base.security_log import ACCESS_WORDS, WORDS, describe

ROOT = pathlib.Path(__file__).resolve().parents[1] / "uniops_base"
REFUSALS = {"permission_denied", "transition_refused", "record_file_refused", "record_print_refused"}
# how the code names an event: emit / event_of / impersonation's _event and _after_commit / #14's
# told(service, ...), a SecurityEvent built by hand, and the provider's lock events (chosen by name, then emitted)
SENT = (r'(?:emit|event_of|_event)\(\s*"([a-z_]+)"', r'told\(\s*self,\s*"([a-z_]+)"',
        r'_after_commit\(\s*[a-z_.]+,\s*"([a-z_]+)"', r'SecurityEvent\(\s*action="([a-z_]+)"',
        r'(?:action\s*=\s*|\belse\s*\\?\s*)"(idp_[a-z_]+)"')
DETAIL = {"target_name": "Nia", "target_user_id": "u-nia", "role_key": "clerk", "org_unit": "LAB", "added": ["a.read"],
          "removed": ["b.read"], "zone_from": None, "zone_to": "office", "record_type": "contact", "rule_action": "read",
          "mode": "own", "field": "email", "level_from": "default", "level_to": "masked", "reason": "grant role",
          "ask": True, "mode_from": "everyone", "mode_to": "per_user"}


def sent() -> set[str]:
    out: set[str] = set()
    for p in ROOT.rglob("*.py"):
        text = p.read_text(encoding="utf-8")
        for pattern in SENT:
            out |= set(re.findall(pattern, text))
    return out


def test_the_scan_finds_the_events_it_should():  # admit: the scan is not empty, so the next test proves something
    found = sent()
    assert {"login_succeeded", "user_role_granted", "idp_address_locked_spray", "impersonation_started",
            "permission_denied", "role_retired", "user_sign_in_code_changed", "sign_in_code_mode_changed"} <= found, \
        sorted(found)


def test_every_event_the_code_sends_is_listed_with_a_label():
    missing = sorted(sent() - set(SECURITY_ACTIONS))
    assert missing == [], f"add these to audit_log.SECURITY_ACTIONS: {missing}"
    assert set(WORDS) | set(ACCESS_WORDS) <= set(SECURITY_ACTIONS)
    assert all(label and label[0].isupper() for label in SECURITY_ACTIONS.values())


def test_only_a_refusal_reads_as_one():
    for action in SECURITY_ACTIONS:
        line = describe(SecurityEvent(action=action, user_name="Ava", detail=dict(DETAIL)))
        assert line.startswith("refused:") == (action in REFUSALS), (action, line)


def test_an_access_event_says_who_did_what_to_whom():
    def line(action, **d):
        return describe(SecurityEvent(action=action, user_name="Ava", detail=d))
    assert line("user_role_granted", target_name="Nia", role_key="clerk", reason="grant role") == \
        "Ava gave Nia the role clerk (reason: grant role)"
    assert line("role_permissions_changed", role_key="clerk", added=["contacts.delete"], removed=[]) == \
        "Ava changed the keys of the role clerk: added contacts.delete"
    assert line("role_retired", role_key="clerk") == "Ava retired the role clerk"
    assert line("role_retired", role_key="clerk", role_label="Clerk desk") == "Ava retired the role Clerk desk"
    assert line("field_access_changed", role_key="clerk", role_label="Clerk desk", record_type="contact",
                field="email", level_from="default", level_to="masked") == \
        "Ava changed the role Clerk desk's access to the field contact.email from default to masked"
    assert line("role_default_changed", role_key="clerk", is_default=True) == \
        "Ava made the role clerk a default role: every new person gets it"
    assert line("role_default_changed", role_key="clerk", is_default=False) == \
        "Ava turned off Default on the role clerk: new people no longer get it"
    assert line("role_zone_changed", role_key="clerk", zone_from=None, zone_to="office") == \
        "Ava changed the role clerk's network zone from anywhere to office"
    assert line("field_access_changed", org_unit="LAB", record_type="contact", field="email", level_from="default",
                level_to="masked") == "Ava changed the unit LAB's access to the field contact.email from default to masked"
    assert line("user_sign_in_code_changed", target_name="Nia", ask=False, reason="new phone") == \
        "Ava turned the sign-in code off for Nia (reason: new phone)"
    assert line("user_sign_in_code_changed", target_name="Ava", ask=True) == "Ava turned the sign-in code on for themselves"
    assert line("sign_in_code_mode_changed", mode_from="everyone", mode_to="per_user") == \
        "Ava changed who is asked for a sign-in code from everyone to the people chosen"
    assert line("user_role_revoked", target_name="Nia", role_key="clerk", login_as_by="Ada") == \
        "Ada acting as Ava took the role clerk from Nia"
