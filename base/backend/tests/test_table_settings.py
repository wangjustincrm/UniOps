"""Table settings (phase 2 gap 12, uniops_base/table_settings.py): the document (schema, known keys, rules on fields
the list filters by and its rows carry, ops and values they allow, numbers in range), a bad code default refused when
its repository is defined, the stale reading with its reason, and the store: read with the list's key, saved and reset
with the write key (optimistic version, audited), the effective document and the capability in the list's /meta."""
from __future__ import annotations

import pytest
import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict

from uniops_base.authorization import PermissionDenied
from uniops_base.errors import BusinessError, InvalidInput
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.services import ReadOnlyService
from uniops_base.table_settings import (DEFAULT_EVERY_SECONDS, DEFAULT_QUIET_MINUTES, TableSettingsService,
                                        candidates, check_doc, default_doc, empty_doc, in_row, stale_reason)
from tests.conftest import AuditRow, TableSettingRow, Thing, actor_with

QUEUED = {"field": "status", "op": "in", "value": ["Queued"]}


def live(*rules, **more):
    return {"schema": 1, "live": {"in_progress": list(rules), **more}}


class ThingRepository(Repository[Thing]):
    model = Thing
    list_fields = ("status", "status_before_hold")
    enums = {"status": ("Queued", "Running", "Done")}
    table_settings = live(QUEUED)  # the code default: checked when the class is defined


class ThingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    status: str


class ThingService(ReadOnlyService):
    repo_cls = ThingRepository
    read_schema = ThingRead
    read_permission = "pt.read"
    resource = Resource(path="/things")


class PtTableSettings(TableSettingsService):
    model = TableSettingRow
    lists = {"things": ThingService}
    write_permission = "pt.config"


# ── the document ─────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_good_document_is_kept_with_its_defaults_filled_in():
    assert check_doc(live(QUEUED), ThingRepository, in_row(ThingService)) == {"schema": 1, "live": {
        "in_progress": [QUEUED], "every_seconds": DEFAULT_EVERY_SECONDS,
        "stop_after_quiet_minutes": DEFAULT_QUIET_MINUTES}}
    assert check_doc(live(QUEUED, every_seconds=60, stop_after_quiet_minutes=None),
                     ThingRepository)["live"]["stop_after_quiet_minutes"] is None
    assert check_doc({"schema": 1}, ThingRepository) == empty_doc()
    assert default_doc(ThingRepository)["live"]["in_progress"] == [QUEUED]


@pytest.mark.parametrize("doc, code, field", [
    ({"live": None}, "table_settings.bad_doc", "doc.schema"),
    ({"schema": 2, "live": None}, "table_settings.bad_schema", "doc.schema"),
    ({"schema": 1, "colour": "red"}, "table_settings.bad_doc", "doc"),
    (live(), "table_settings.bad_doc", "doc.live.in_progress"),
    (live({"field": "secret", "op": "eq", "value": "x"}), "table_settings.unknown_field",
     "doc.live.in_progress[0].field"),
    (live({"field": "status", "op": "contains", "value": "Q"}), "table_settings.bad_doc", "doc.live.in_progress[0].op"),
    (live({"field": "status", "op": "in", "value": ["Sending"]}), "table_settings.bad_doc",
     "doc.live.in_progress[0].value"),
    (live(QUEUED, every_seconds=4), "table_settings.bad_doc", "doc.live.every_seconds"),
    (live(QUEUED, stop_after_quiet_minutes=31), "table_settings.bad_doc", "doc.live.stop_after_quiet_minutes"),
])
def test_a_document_the_list_cannot_use_is_refused_naming_the_bad_part(doc, code, field):
    with pytest.raises(InvalidInput) as e:
        check_doc(doc, ThingRepository, in_row(ThingService))
    assert e.value.code == code and e.value.details["field"] == field


def test_a_field_the_rows_do_not_carry_is_refused_and_not_offered():
    rule = {"field": "status_before_hold", "op": "is_null"}
    assert check_doc(live(rule), ThingRepository)  # the repository alone filters by it
    assert stale_reason(live(rule), ThingRepository, in_row(ThingService))  # but its rows do not carry it
    assert [c["name"] for c in candidates(ThingService)] == ["status"]


def test_a_bad_code_default_stops_the_repository_being_defined():
    with pytest.raises(TypeError, match="table_settings"):
        class Bad(Repository[Thing]):  # noqa: F841
            model = Thing
            list_fields = ("status",)
            table_settings = live({"field": "status", "op": "contains", "value": "x"})


# ── the store ────────────────────────────────────────────────────────────────────────────────────────────────────
SENT = live({"field": "status", "op": "in", "value": ["Queued", "Running"]}, every_seconds=10)


@pytest.fixture
async def store(clean, uow_factory):  # noqa: ARG001
    return uow_factory


async def test_reading_needs_the_lists_key_and_saving_the_write_key(store):
    reader, admin, nobody = actor_with("pt.read"), actor_with("pt.read", "pt.config", name="Ada"), actor_with()
    async with store(nobody) as u:
        with pytest.raises(PermissionDenied):  # deny: not even the list
            await PtTableSettings(u).get("things")
    async with store(reader) as u:
        got = await PtTableSettings(u).get("things")  # admit
        assert got.effective == got.default and got.saved is None
        with pytest.raises(PermissionDenied):  # deny: reading is not changing
            await PtTableSettings(u).save("things", SENT, None)
    async with store(admin) as u:
        saved = await PtTableSettings(u).save("things", SENT, None)  # admit
        await u.commit()
    assert saved.effective["live"]["every_seconds"] == 10 and saved.saved.version == 1
    assert saved.saved.updated_by_name == "Ada"
    async with store(admin) as u:
        with pytest.raises(BusinessError) as e:  # an old version: changed elsewhere
            await PtTableSettings(u).save("things", SENT, None)
        assert e.value.code == "entity.stale"
    async with store(admin) as u:
        back = await PtTableSettings(u).reset("things", 1)
        await u.commit()
    assert back.saved is None and back.effective == default_doc(ThingRepository)
    async with store.session_factory() as s:
        assert await s.scalar(sa.select(sa.func.count()).select_from(AuditRow)
                              .where(AuditRow.entity == "pt_table_settings")) >= 2  # saved and reset: audited


async def test_a_stored_document_that_no_longer_fits_is_stale_and_the_default_applies(store):
    async with store.session_factory() as s:
        s.add(TableSettingRow(resource="things", doc=live({"field": "status", "op": "eq", "value": "Gone"}),
                              version=1, created_by_name="SYSTEM"))
        await s.commit()
    async with store(actor_with("pt.read")) as u:
        got = await PtTableSettings(u).get("things")
    assert got.stale and "Gone" in got.stale_reason and got.effective == default_doc(ThingRepository)


async def test_the_lists_meta_carries_the_effective_settings_and_who_may_change_them(store):
    async with store(actor_with("pt.read", "pt.config")) as u:
        await PtTableSettings(u).save("things", SENT, None)
        await u.commit()
    async with store(actor_with("pt.read")) as u:
        meta = await ThingService(u).meta()
    assert meta["table_settings"]["live"]["every_seconds"] == 10
    assert meta["capabilities"]["table_settings"] == {"allowed": False}  # deny
    async with store(actor_with("pt.read", "pt.config")) as u:
        assert (await ThingService(u).meta())["capabilities"]["table_settings"] == {"allowed": True}  # admit


async def test_served_at_table_settings(store):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from uniops_base.table_settings import table_settings_router
    admin = actor_with("pt.read", "pt.config")

    async def uow():
        async with store(admin) as u:
            yield u
    api = FastAPI()
    api.include_router(table_settings_router(PtTableSettings, uow=uow))
    async with AsyncClient(transport=ASGITransport(app=api), base_url="http://t") as c:
        got = await c.get("/table-settings", params={"resource": "things"})
        saved = await c.put("/table-settings", params={"resource": "things"}, json={"doc": SENT})
    assert got.status_code == 200 and got.json()["saved"] is None
    assert saved.status_code == 200 and saved.json()["saved"]["version"] == 1


def test_a_flag_is_offered_and_kept_as_true_or_false_text():
    from tests.conftest import WidgetRepository, WidgetService
    [active] = [c for c in candidates(WidgetService) if c["name"] == "active"]
    assert active["type"] == "bool" and active["enum_values"] == ["true", "false"]  # the form shows Yes / No
    doc = check_doc(live({"field": "active", "op": "eq", "value": False}), WidgetRepository)
    assert doc["live"]["in_progress"][0]["value"] == "false"  # admit: a JSON flag, kept as text
    assert check_doc(live({"field": "active", "op": "eq", "value": "true"}), WidgetRepository)  # text too
    with pytest.raises(InvalidInput) as e:  # deny: no other value
        check_doc(live({"field": "active", "op": "eq", "value": "maybe"}), WidgetRepository)
    assert e.value.details["field"] == "doc.live.in_progress[0].value"


def test_an_enum_s_labels_are_offered_and_its_values_kept():
    class Labelled(ThingRepository):
        enums = {"status": {"Queued": "Waiting", "Running": "At work", "Done": "Finished"}}
        table_settings = None

    class LabelledService(ThingService):
        repo_cls = Labelled
    [status] = [c for c in candidates(LabelledService) if c["name"] == "status"]
    assert status["enum_values"] == ["Queued", "Running", "Done"]
    assert status["enum_labels"] == {"Queued": "Waiting", "Running": "At work", "Done": "Finished"}
    assert "enum_labels" not in next(c for c in candidates(ThingService) if c["name"] == "status")
    assert check_doc(live(QUEUED), Labelled)["live"]["in_progress"][0]["value"] == ["Queued"]  # admit: a value
    with pytest.raises(BusinessError):  # deny: a label is not a value
        check_doc(live({"field": "status", "op": "in", "value": ["Waiting"]}), Labelled)
