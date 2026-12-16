"""Table settings, the document (platform/table_settings.py): what a saved or a code default document may say — the
schema, only known keys, rules in the view filter grammar on fields the list filters by and its rows carry, the ops
and values those fields allow, the numbers in range — the stale reading with its reason, the candidates a rule may
use, and a bad code default refused when its repository is defined."""
import pytest

from app.models.orders import Order
from app.platform.errors import InvalidInput
from app.platform.repository import Repository
from app.platform.table_settings import (
    DEFAULT_EVERY_SECONDS, DEFAULT_QUIET_MINUTES, candidates, check_doc, default_doc, empty_doc, in_row, stale_reason,
)
from app.services.invoicing.invoice_views import InvoiceRepository, InvoiceService
from app.services.orders.order_views import OrderRepository, OrderService


def live(*rules, **more):
    return {"schema": 1, "live": {"in_progress": list(rules), **more}}


QUEUED = {"field": "status", "op": "in", "value": ["Queued"]}


def test_a_good_document_is_kept_with_its_defaults_filled_in():
    doc = check_doc(live(QUEUED), InvoiceRepository, in_row(InvoiceService))
    assert doc == {"schema": 1, "live": {"in_progress": [QUEUED], "every_seconds": DEFAULT_EVERY_SECONDS,
                                         "stop_after_quiet_minutes": DEFAULT_QUIET_MINUTES}}
    no_cap = check_doc(live(QUEUED, every_seconds=60, stop_after_quiet_minutes=None), InvoiceRepository)
    assert no_cap["live"]["every_seconds"] == 60 and no_cap["live"]["stop_after_quiet_minutes"] is None
    assert check_doc({"schema": 1, "live": None}, InvoiceRepository) == empty_doc()
    assert check_doc({"schema": 1}, InvoiceRepository) == empty_doc()
    # the ops of the grammar: eq one value, in a list, the empty tests none
    rules = [{"field": "status", "op": "eq", "value": "Queued"}, {"field": "sent_at", "op": "is_null", "value": None},
             {"field": "error", "op": "not_null"}]
    assert [r["op"] for r in check_doc(live(*rules), InvoiceRepository)["live"]["in_progress"]] == ["eq", "is_null", "not_null"]


@pytest.mark.parametrize("doc, code, field", [
    ({"live": None}, "table_settings.bad_doc", "doc.schema"),
    ({"schema": 2, "live": None}, "table_settings.bad_schema", "doc.schema"),
    ({"schema": 1, "colour": "red"}, "table_settings.bad_doc", "doc"),                         # an unknown key
    (live(QUEUED, colour="red"), "table_settings.bad_doc", "doc.live"),
    (live({**QUEUED, "label": "x"}), "table_settings.bad_doc", "doc.live.in_progress[0]"),
    (live(), "table_settings.bad_doc", "doc.live.in_progress"),                                  # no rules: live null
    (live({"field": "secret", "op": "eq", "value": "x"}), "table_settings.unknown_field", "doc.live.in_progress[0].field"),
    (live({"field": "status", "op": "contains", "value": "Q"}), "table_settings.bad_doc", "doc.live.in_progress[0].op"),
    (live({"field": "status", "op": "in", "value": "Queued"}), "table_settings.bad_doc", "doc.live.in_progress[0].value"),
    (live({"field": "status", "op": "in", "value": []}), "table_settings.bad_doc", "doc.live.in_progress[0].value"),
    (live({"field": "status", "op": "in", "value": ["Sending"]}), "table_settings.bad_doc", "doc.live.in_progress[0].value"),
    (live({"field": "status", "op": "eq", "value": None}), "table_settings.bad_doc", "doc.live.in_progress[0].value"),
    (live({"field": "error", "op": "is_null", "value": "x"}), "table_settings.bad_doc", "doc.live.in_progress[0].value"),
    (live(QUEUED, every_seconds=4), "table_settings.bad_doc", "doc.live.every_seconds"),
    (live(QUEUED, every_seconds=61), "table_settings.bad_doc", "doc.live.every_seconds"),
    (live(QUEUED, every_seconds=True), "table_settings.bad_doc", "doc.live.every_seconds"),
    (live(QUEUED, stop_after_quiet_minutes=0), "table_settings.bad_doc", "doc.live.stop_after_quiet_minutes"),
    (live(QUEUED, stop_after_quiet_minutes=31), "table_settings.bad_doc", "doc.live.stop_after_quiet_minutes"),
])
def test_a_document_the_list_cannot_use_is_refused_naming_the_bad_part(doc, code, field):
    with pytest.raises(InvalidInput) as e:
        check_doc(doc, InvoiceRepository, in_row(InvoiceService))
    assert (e.value.code, e.value.details["field"]) == (code, field)


def test_a_rule_needs_a_field_the_rows_carry_and_never_a_gated_one():
    # item_code is filterable on invoices ("has a line with item"), but no row carries it: nothing on screen to match.
    with pytest.raises(InvalidInput) as e:
        check_doc(live({"field": "item_code", "op": "in", "value": ["X"]}), InvoiceRepository, in_row(InvoiceService))
    assert e.value.code == "table_settings.unknown_field"
    # customer_id is gated on orders: it does not exist for some people, and the setting applies to everyone.
    assert "customer_id" in OrderRepository.gated
    with pytest.raises(InvalidInput):
        check_doc(live({"field": "customer_id", "op": "not_null"}), OrderRepository, in_row(OrderService))


def test_the_candidates_are_the_row_fields_a_rule_may_use_hidden_ones_too():
    by_name = {c["name"]: c for c in candidates(OrderService)}
    # fulfillment_status / invoice_status are meta_hidden: not in /meta's fields, but a rule may use them.
    assert {"fulfillment_status", "invoice_status"} <= set(OrderRepository.meta_hidden)
    assert by_name["fulfillment_status"]["type"] == "enum" and "940 Generated" in by_name["fulfillment_status"]["enum_values"]
    assert by_name["invoice_status"]["ops"] == ["eq", "in", "is_null", "not_null"]
    assert "customer_id" not in by_name  # gated
    assert all(set(c["ops"]) <= {"eq", "in", "is_null", "not_null"} and c["ops"] for c in by_name.values())
    names = {c["name"] for c in candidates(InvoiceService)}
    assert "status" in names and "item_code" not in names


def test_a_stored_document_that_no_longer_fits_is_stale_with_its_reason():
    assert stale_reason(live(QUEUED), InvoiceRepository, in_row(InvoiceService)) is None
    assert "no field 'gone'" in stale_reason(live({"field": "gone", "op": "eq", "value": "x"}), InvoiceRepository)
    assert "has no value 'Sending'" in stale_reason(live({"field": "status", "op": "in", "value": ["Sending"]}), InvoiceRepository)
    assert "schema 0" in stale_reason({"schema": 0, "live": None}, InvoiceRepository)


def test_a_list_without_a_default_has_nothing_live():
    class Plain(Repository[Order]):
        model = Order
        list_fields = ("order_number",)
    assert default_doc(Plain) == {"schema": 1, "live": None}


@pytest.mark.parametrize("doc", [
    live({"field": "nope", "op": "eq", "value": "x"}),                       # not filterable
    live({"field": "fulfillment_status", "op": "contains", "value": "x"}),   # an op the field does not allow here
    live({"field": "fulfillment_status", "op": "in", "value": ["Sending"]}),  # not one of its values
    {"schema": 1, "live": {"in_progress": [], "every_seconds": 5}},
])
def test_a_bad_code_default_is_refused_when_the_repository_is_defined(doc):
    with pytest.raises(TypeError, match="table_settings"):
        class Bad(Repository[Order]):  # noqa: F841
            model = Order
            list_fields = ("fulfillment_status",)
            enums = {"fulfillment_status": ("940 Generated",)}
            table_settings = doc


def test_a_good_code_default_is_kept_checked():
    class Good(Repository[Order]):
        model = Order
        list_fields = ("fulfillment_status",)
        enums = {"fulfillment_status": ("940 Generated",)}
        table_settings = live({"field": "fulfillment_status", "op": "in", "value": ["940 Generated"]})
    assert Good.table_settings["live"]["every_seconds"] == DEFAULT_EVERY_SECONDS
