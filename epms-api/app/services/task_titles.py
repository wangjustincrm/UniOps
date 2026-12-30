"""Task Inbox titles written by epms-api (ISS-0272, ISS-0308).

One pattern for the task types only epms-api writes:

    <Label in Title Case> — <document number>[ — <context>]

e.g. "Awaiting Credit Note — INV-2026-0899", "Create Payment Application —
PO-400-2611-34", "Collect Goods — GR-20261116-0015 — Pump delivery". The label
is the task type's label (EPMS.md §3.7.1 task table) or, for a task that is
retitled on the way (INV-3WM-005, INV-MATCH-009), that state's label. The
context is only what a title already carried before this rule: the document's
own title, an agreement number, a period, or the reason an NC order was not
imported. Rows written before the rule keep their old titles.

Types the approval engine (approval-api) also writes — create_po, place_order,
create_prepayment_pa, approve_* / revise_* — keep the engine's wording when
epms-api writes them ("Create PO: PR-… — <title>"), so one inbox group never
mixes two styles; they go through fit_title() for the length cap only.

Every title fits tasks.title (ISS-0308): a GR or PR title may itself be 255
characters, and label + number + that title used to overflow the column and
fail the whole request with a 500. When too long, the LAST part (the document
title / context) is shortened and ends with "…"; the label and the number are
kept whole.
"""
from app.models.task import Task

SEP = " — "
ELLIPSIS = "…"

#: tasks.title length, read from the model so the two cannot drift apart.
MAX_LEN: int = Task.__table__.c.title.type.length


def fit_title(head: str, tail: object = None) -> str:
    """head + tail, shortening only the tail (with "…") to fit tasks.title."""
    tail = "" if tail is None else str(tail)
    text = head + tail
    if len(text) <= MAX_LEN:
        return text
    room = MAX_LEN - len(head) - len(ELLIPSIS)
    if room > 0:
        return head + tail[:room].rstrip() + ELLIPSIS
    # The head alone does not fit (not reachable with real numbers and labels).
    return text[:MAX_LEN - len(ELLIPSIS)] + ELLIPSIS


def task_title(label: str, number: str | None, *context: object) -> str:
    """Join the label, the document number and any non-empty context."""
    parts = [label]
    if number:
        parts.append(str(number))
    for item in context:
        text = "" if item is None else str(item).strip()
        if text:
            parts.append(text)
    if len(parts) == 1:
        return fit_title(label)
    return fit_title(SEP.join(parts[:-1]) + SEP, parts[-1])
