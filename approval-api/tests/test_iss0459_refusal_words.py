"""ISS-0459: engine refusals name the document and status in words.

A user who approved from a stale page read "Cannot approve BUDGET_PLAN in
status approved" (and "This VMS_VISIT has already moved past ..."): the
internal type code and the raw stored status.
"""
from app.crud.engine import (
    msg_cannot_submit, msg_refused_in_status, refusal_name, status_words,
)


def test_type_names_are_words():
    assert refusal_name("budget_plan") == "budget plan"
    assert refusal_name("vms_visit") == "visitor visit"
    assert refusal_name("po") == "PO"
    assert refusal_name("pa_dir") == "PA"
    assert refusal_name("exp") == "General Expense"
    assert refusal_name("tra") == "Travel Application"
    assert refusal_name("cfm_abc") == "claim"
    # An unknown code never comes back in capitals with underscores.
    assert refusal_name("new_doc") == "new doc"


def test_status_words():
    assert status_words("approved") == "Approved"
    assert status_words("in_review") == "In Review"
    assert status_words(None) == "in another state"


def test_sentences_have_no_codes_and_say_refresh():
    for text in (
        msg_refused_in_status("approved", "budget_plan", "approved"),
        msg_refused_in_status("rejected", "vms_visit", "approved"),
        msg_cannot_submit("agr", "pending_approval"),
    ):
        assert "_" not in text and "\x27" not in text
        assert "refresh the page" in text
    assert msg_refused_in_status("approved", "budget_plan", "approved") == (
        "This budget plan cannot be approved while it is Approved — "
        "refresh the page to see where it is now."
    )


def test_types_with_their_own_approval_column_name_no_status():
    # VMS shows "Confirmed" while the engine holds approval_status "approved";
    # "while it is Approved" contradicted the page (retest 29/12/2026).
    assert msg_refused_in_status("approved", "vms_visit", "approved") == (
        "This visitor visit can no longer be approved — "
        "refresh the page to see where it is now."
    )
    assert "while it is" not in msg_refused_in_status("approved", "posign", "approved")
    assert "while it is Approved" in msg_refused_in_status("approved", "po", "approved")
