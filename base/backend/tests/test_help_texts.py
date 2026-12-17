"""Help texts on the server (uniops_base/help_texts.py, phase 2 gap 15): a text is short and has a body, sections are
named once, the buttons a text names are listed for the label check, and GET /help/texts serves only the sections this
person may read (none: refused)."""
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from uniops_base.authorization import PermissionDenied
from uniops_base.help_texts import (MAX_BODY, Help, HelpSection, HelpService, buttons_named, check_sections,
                                    help_router)
from tests.conftest import actor_with

STATUSES = HelpSection("statuses", "pt.read", {
    "Waiting": Help("Waiting to be sent. Send now sends it at once.", ("Send now",)),
    "Done": Help("Nothing left to do."),
})
TERMS = HelpSection("terms", "pt.config", {"Unit": Help("The part of the organization a record is filed to.")})
Texts = HelpService.of(STATUSES, TERMS)


def test_a_text_is_short_and_says_something():
    assert Help("x" * MAX_BODY).body  # admit: the limit itself
    with pytest.raises(ValueError, match="at most"):
        Help("x" * (MAX_BODY + 1))
    with pytest.raises(ValueError, match="body"):
        Help("  ")


def test_a_section_is_named_once_and_holds_only_texts():
    with pytest.raises(ValueError, match="twice"):
        HelpService.of(STATUSES, HelpSection("statuses", "pt.read"))
    with pytest.raises(TypeError, match="not a Help"):
        check_sections([HelpSection("terms", "pt.read", {"Unit": "a string"})])


def test_the_buttons_a_text_names_are_listed_for_the_label_check():
    assert buttons_named(Texts.sections) == {"statuses.Waiting": ("Send now",)}


async def test_only_the_sections_this_person_may_read(clean, uow_factory):  # noqa: ARG001
    async with uow_factory(actor_with("pt.read")) as u:
        got = await Texts(u).texts()
    assert got == {"statuses": {"Waiting": {"body": STATUSES.texts["Waiting"].body},
                                "Done": {"body": "Nothing left to do."}}}  # not the terms (pt.config)
    async with uow_factory(actor_with("pt.read", "pt.config")) as u:
        assert set(await Texts(u).texts()) == {"statuses", "terms"}  # admit both
    async with uow_factory(actor_with()) as u:
        with pytest.raises(PermissionDenied):  # deny: none of them
            await Texts(u).texts()


async def test_served_at_help_texts(clean, uow_factory):  # noqa: ARG001
    reader = actor_with("pt.read")

    async def uow():
        async with uow_factory(reader) as u:
            yield u
    api = FastAPI()
    api.include_router(help_router(Texts, uow=uow))
    async with AsyncClient(transport=ASGITransport(app=api), base_url="http://t") as c:
        r = await c.get("/help/texts")
    assert r.status_code == 200 and list(r.json()) == ["statuses"]
