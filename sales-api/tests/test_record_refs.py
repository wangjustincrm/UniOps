"""Records and references (user 2026-11-27): a record with a page of its own is a type, declared by its list's
service; every list field that names such a record declares its Ref, sent in /meta, so the client links it; and
whether a link opens for this person is its record type's read permission (app/platform/records.py), which its list
declares too — one key for the list, the page and the link."""
import re
from dataclasses import replace
from pathlib import Path

import pytest

from app.platform import record_types as rt
from app.platform.record_types import Ref, read_permission_of, record_types
from app.platform.records import RECORD_TYPES
from tests.test_list_resources import LISTS
from tests.test_orders import env  # noqa: F401 — env is a fixture
from tests.test_orders_api import NOBODY, READER, api  # noqa: F401 — api is a fixture

# A field named like this names a record of that type: it declares the Ref, unless it is the list's own key.
NAMED = {"sales.item": r"item_code", "sales.lot": r"lot", "sales.order": r"order_id|order_ref|order_number|parent_order_id",
         "sales.gateway_settlement": r"settlement_id|settlement_ref"}
OWN_KEY = {("OrderService", "order_number"), ("ItemService", "item_code")}
# The types to come with their pages (partner, invoice, transfer, document, …) are added to NAMED then.


def test_the_record_types_and_the_list_each_belongs_to():
    assert {t: s.__name__ for t, s in record_types().items()} == {
        "sales.order": "OrderService", "sales.item": "ItemService", "sales.lot": "LotService",
        "sales.invoice": "InvoiceService", "sales.transfer": "TransferService", "sales.document": "DocumentService",
        "sales.gateway_settlement": "SettlementRowService",
        "sales.customer": "CustomerService"}
    assert read_permission_of("sales.item") == "sales.read"


def test_a_type_s_list_shows_that_type_s_model_and_reads_by_its_permission():
    """One source: a list says which record type it holds; the type (records.py) is that list's model, and the
    list's read_permission is the type's read."""
    for name, svc in record_types().items():
        t = RECORD_TYPES.get(name)
        assert (svc.repo_cls.record_model or svc.repo_cls.model, svc.read_permission) == (t.model, t.read), name


# The client declares each record page once (app/records/recordPages.tsx: `declare({ type: '<record type>', … })`).
FRONT_TYPES = Path(__file__).resolve().parents[2] / "sales" / "src" / "app" / "records" / "recordPages.tsx"


def front_record_types(source: str) -> set[str]:
    """The record types the client declares a page for (each `declare({ type: … })` in RECORD_PAGES)."""
    body = source.split("export const RECORD_PAGES = [", 1)[1].split("] as const", 1)[0]
    return set(re.findall(r"declare\(\{\s*(?://[^\n]*\n\s*)*type: '([^']+)'", body))  # a comment line may come first


def test_the_client_pages_are_the_record_types_with_a_list():
    """The client keys its pages by the server's record type keys: a short or a misspelt key fails here."""
    assert front_record_types(FRONT_TYPES.read_text()) == set(record_types())
    assert front_record_types("export const RECORD_PAGES = [\n  declare({ type: 'item', noun: 'Item' }),\n] as const") == {"item"} != set(record_types())


FRONT = Path(__file__).resolve().parents[2] / "sales" / "src"
RECORD_KEY = re.compile(r"\{ ?type: '([^']*)', key:")  # a record named in the client: { type: '<record type>', key: … }


def client_record_keys(root: Path) -> list[tuple[str, str]]:
    """Every record named in the client's own code (not platform-ui, whose tests use made-up types): (file, type)."""
    return [(str(p.relative_to(root)), t) for p in sorted(root.rglob("*.ts*")) if "platform-ui" not in p.parts
            for t in RECORD_KEY.findall(p.read_text(encoding="utf-8"))]


def test_every_record_the_client_names_is_a_record_type_with_a_page():
    """RefLink / RecordSheet / a list's recordKey take any string: a short or misspelt type here would only show as
    plain text, so it fails here instead."""
    named = client_record_keys(FRONT)
    assert len(named) >= 7 and {t for _f, t in named} == {"sales.order", "sales.item", "sales.lot", "sales.invoice", "sales.transfer",
                                                          "sales.document", "sales.gateway_settlement", "sales.customer"}
    assert [t for _f, t in named if t not in record_types()] == []
    assert RECORD_KEY.findall("<RefLink record={{ type: 'item', key: code }}>") == ["item"]  # the pattern bites


def test_a_name_that_is_not_a_record_type_has_no_read_permission():
    assert read_permission_of("sales.order") == "sales.read"
    with pytest.raises(KeyError, match="'item' is not a record type"):
        read_permission_of("item")  # the short name of before


def test_a_second_list_for_a_type_is_refused():
    class Other:
        read_permission = "x"
    with pytest.raises(TypeError, match="record type 'sales.item'"):
        rt.register("sales.item", Other)
    assert record_types()["sales.item"].__name__ == "ItemService"


@pytest.mark.parametrize("svc", LISTS, ids=lambda c: c.__name__)
def test_every_field_that_names_a_record_links_it(svc):
    """A new column named like a record's key fails here until it declares its Ref (or is the list's own key)."""
    fields = {f["name"]: f for f in svc.repo_cls.field_meta(svc.read_schema) if f["in_row"]}
    missing = [(n, t) for t, pat in NAMED.items() for n, f in fields.items()
               if re.fullmatch(pat, n) and (svc.__name__, n) not in OWN_KEY and (f.get("ref") or {}).get("type") != t]
    assert missing == []


@pytest.mark.parametrize("svc", [c for c in LISTS if c.repo_cls.refs], ids=lambda c: c.__name__)
def test_every_ref_is_a_known_type_and_its_key_is_in_the_row(svc):
    fields = {f["name"]: f for f in svc.repo_cls.field_meta(svc.read_schema)}
    for name, ref in svc.repo_cls.refs.items():
        assert ref.type in RECORD_TYPES and ref.type in record_types(), (name, ref)
        assert fields[name]["in_row"] and fields[ref.key or name]["in_row"], (name, ref)
        assert fields[name]["ref"] == {"type": ref.type, "key": ref.key or name}


def test_a_detail_names_only_known_types_and_meta_says_them():
    from app.services.orders.order_views import OrderService
    assert OrderService.repo_cls.detail_refs == ("sales.item", "sales.lot")
    for svc in LISTS:
        assert set(svc.repo_cls.detail_refs) <= set(record_types()), svc.__name__


async def test_orders_meta_says_the_types_its_detail_names(api):  # noqa: F811
    assert (await api.get("/api/v1/orders/meta", headers=READER)).json()["refs"] == {
        "sales.item": {"readable": True}, "sales.lot": {"readable": True}, "sales.order": {"readable": True}}


def test_lists_with_refs():
    assert sum(1 for c in LISTS if c.repo_cls.refs) >= 9
    assert Ref("sales.order", "order_id").as_dict("order_ref") == {"type": "sales.order", "key": "order_id"}


async def test_meta_says_per_type_whether_this_person_may_read_it(api, monkeypatch):  # noqa: F811
    meta = (await api.get("/api/v1/lots/meta", headers=READER)).json()
    assert meta["refs"] == {"sales.item": {"readable": True}, "sales.lot": {"readable": True}, "sales.order": {"readable": True}}
    assert next(f for f in meta["fields"] if f["name"] == "order_ref")["ref"] == {"type": "sales.order", "key": "order_id"}
    assert "ref" not in next(f for f in meta["fields"] if f["name"] == "partner_name")
    assert (await api.get("/api/v1/config/carriers/meta", headers=READER)).json()["refs"] == {}
    # The item's record type's read decides: without it, the link is not offered (the list itself still reads).
    monkeypatch.setitem(RECORD_TYPES._items, "sales.item", replace(RECORD_TYPES.get("sales.item"), read="sales.config"))
    meta = (await api.get("/api/v1/lots/meta", headers=READER)).json()
    assert meta["refs"]["sales.item"] == {"readable": False} and meta["refs"]["sales.order"] == {"readable": True}
    assert (await api.get("/api/v1/lots/meta", headers=NOBODY)).status_code == 403


async def test_one_question_for_every_type_for_tables_without_meta(api, monkeypatch):  # noqa: F811
    # Built from the one registry (records.py): every type, its label, readable = may its `read`. No second list.
    got = (await api.get("/api/v1/record-types", headers=READER)).json()
    assert set(got) == set(RECORD_TYPES)
    assert {k: got[k] for k in ("sales.item", "sales.lot", "sales.order")} == {
        "sales.item": {"label": "Item", "readable": True}, "sales.lot": {"label": "Lot", "readable": True},
        "sales.order": {"label": "Order", "readable": True}}
    assert all(v["label"] == RECORD_TYPES.get(k).label for k, v in got.items())
    monkeypatch.setitem(RECORD_TYPES._items, "sales.lot", replace(RECORD_TYPES.get("sales.lot"), read="sales.config"))
    assert (await api.get("/api/v1/record-types", headers=READER)).json()["sales.lot"] == {"label": "Lot", "readable": False}
    assert (await api.get("/api/v1/record-types", headers=NOBODY)).status_code == 403
