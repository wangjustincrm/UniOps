"""services/assistant_port: the modules' /assistant-data as one, and what is said when one is down."""
import uuid

import httpx
import pytest
from sqlalchemy import select

from app.core.ontology import REGISTRY
from app.models.assistant_saved_question import AssistantSavedQuestion
from app.models.assistant_usage import AssistantUsage
from app.services import assistant_port, rule_book
from tests.conftest import MODULES


def port(token="tok", db=None, user=None):
    return assistant_port.of(db, user=user, token=token)


# ── The definitions ──────────────────────────────────────────────────────────

async def test_definitions_are_read_once_and_in_the_order_the_planner_had(services, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(assistant_port.time, "monotonic", lambda: now[0])
    await assistant_port.refresh(port())
    await assistant_port.refresh(port())
    assert services.paths() == ["definitions"] * 5
    assert list(REGISTRY) == ["purchase_order", "vendor", "payment_record", "mrp_mps_line", "material",
                              "user", "department", "budget_plan"]
    assert assistant_port.owners()["department"] == "epms" and assistant_port.owners()["material"] == "mdm"
    assert REGISTRY["purchase_order"].fields["number"].doc_number == "PO"
    now[0] += assistant_port._KEPT_SECONDS + 1
    await assistant_port.refresh(port())
    assert len(services.paths()) == 10 and list(REGISTRY)[0] == "purchase_order"


async def test_a_module_that_is_down_is_asked_again_soon_and_keeps_what_it_defined(services, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(assistant_port.time, "monotonic", lambda: now[0])
    services.down = {"finance"}
    await assistant_port.refresh(port())
    assert "payment_record" not in REGISTRY and "vendor" in REGISTRY
    services.down = set()
    now[0] += assistant_port._PARTIAL_KEPT_SECONDS + 1
    await assistant_port.refresh(port())
    assert list(REGISTRY)[2] == "payment_record"
    services.down = {"finance", "epms"}
    now[0] += assistant_port._KEPT_SECONDS + 1
    await assistant_port.refresh(port())
    assert "payment_record" in REGISTRY and "vendor" in REGISTRY


async def test_without_epms_the_others_are_there_and_with_none_nothing_is(services):
    services.down = {"epms"}
    await assistant_port.refresh(port())
    assert list(REGISTRY) == ["payment_record", "mrp_mps_line", "material", "budget_plan"]
    assert [e["name"] for e in (await port().ask("schema"))["entities"]] == list(REGISTRY)
    assert (await port().ask("schema"))["unavailable"] == ["epms"]


async def test_with_every_module_down_there_is_no_assistant(services):
    services.down = {"epms", "finance", "mrp", "mdm", "budget", "oa"}
    with pytest.raises(assistant_port.DataUnavailable):
        await assistant_port.refresh(port())
    with pytest.raises(assistant_port.DataUnavailable):
        await rule_book.refresh(port())


async def test_a_module_that_refuses_the_connection_is_waited_for_once(monkeypatch, services):
    now, tried = [1000.0], []
    monkeypatch.setattr(assistant_port.time, "monotonic", lambda: now[0])

    def refused(request):
        tried.append(str(request.url))
        raise httpx.ConnectError("refused")
    http = httpx.AsyncClient(transport=httpx.MockTransport(refused))
    monkeypatch.setattr(assistant_port, "client", lambda: http)
    for _ in range(3):
        with pytest.raises(assistant_port.DataUnavailable):
            await port().ask("caller")
    assert len(tried) == 1
    with pytest.raises(assistant_port.DataUnavailable):
        await port().ask("plan", material=None, month=None, week=None)
    assert len(tried) == 2                       # another module is tried
    now[0] += assistant_port._DOWN_SECONDS + 0.1
    with pytest.raises(assistant_port.DataUnavailable):
        await port().ask("caller")
    assert len(tried) == 3


async def test_an_entity_no_longer_defined_is_gone(services, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(assistant_port.time, "monotonic", lambda: now[0])
    await assistant_port.refresh(port())
    services.answers[("finance", "definitions")] = {"entities": []}
    now[0] += assistant_port._KEPT_SECONDS + 1
    await assistant_port.refresh(port())
    assert "payment_record" not in REGISTRY and "payment_record" not in assistant_port.owners()


# ── Queries ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("entity,module", [("purchase_order", "epms"), ("department", "epms"), ("payment_record", "finance"),
                                           ("budget_plan", "budget"), ("material", "mdm"), ("mrp_mps_line", "mrp")])
async def test_a_query_goes_to_the_owner_under_the_callers_token(services, entity, module):
    await assistant_port.refresh(port())
    services.asked.clear()
    services.answers.update({(module, "query"): {"rows": [1]}, (module, "export"): {"rows": [1, 2]}})
    assert await port("abc").query({"entity": entity}) == {"rows": [1]}
    assert await port("abc").export({"entity": entity}) == {"rows": [1, 2]}
    assert services.asked == [(module, "POST", p, {"entity": entity}, "Bearer abc") for p in ("query", "export")]


async def test_an_unknown_entity_and_a_missing_token_send_nothing(services):
    await assistant_port.refresh(port())
    services.asked.clear()
    with pytest.raises(assistant_port.QueryRejected, match="Unknown entity"):
        await port().query({"entity": "nope"})
    with pytest.raises(assistant_port.DataUnavailable):
        await port(None).query({"entity": "vendor"})
    assert await port().near_numbers("nope", "number", "x") == []
    assert services.asked == []


@pytest.mark.parametrize("answer,error", [
    (httpx.Response(422, json={"detail": "no field x"}), assistant_port.QueryRejected),
    (httpx.Response(504, json={}), assistant_port.QueryTimedOut),
    (httpx.Response(500), assistant_port.DataUnavailable), (httpx.Response(401), assistant_port.DataUnavailable),
])
async def test_the_errors(services, answer, error):
    await assistant_port.refresh(port())
    services.answers[("epms", "query")] = answer
    with pytest.raises(error):
        await port().query({"entity": "vendor"})


# ── Answers by name ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,module", [
    ("workflow", "epms"), ("caller", "epms"), ("rule_says", "epms"), ("payment", "epms"), ("plan", "mrp"),
    ("producible", "mrp"), ("budget_variance", "budget"), ("account_balance", "budget"), ("report_lineage", "budget"),
    ("payment_records", "finance"), ("rules_filled", "oa")])
async def test_an_answer_is_asked_of_whoever_serves_it(services, name, module):
    services.answers[(module, f"answer/{name}")] = {"said": name}
    assert await port().ask(name, x=1) == {"said": name}
    assert services.asked == [(module, "POST", f"answer/{name}", {"x": 1}, "Bearer tok")]


@pytest.mark.parametrize("doc_type,module", [("exp", "oa"), ("mil", "oa"), ("trv", "oa"), ("tra", "oa"), ("cfm", "oa"),
                                             ("pr", "epms"), ("pa", "epms"), ("budget_plan", "epms")])
async def test_a_chain_is_asked_of_whoever_the_document_belongs_to(services, doc_type, module):
    services.answers[(module, "answer/process")] = {"steps": []}
    assert await port().ask("process", doc_type=doc_type) == {"steps": []}
    assert services.asked == [(module, "POST", "answer/process", {"doc_type": doc_type}, "Bearer tok")]


def _hang(monkeypatch, services, *modules, paths=None):
    """These modules take the request and never answer; returns what they were asked."""
    waited = []

    def handler(request):
        url = str(request.url)
        module = next(m for p, m in MODULES.items() if p in url)
        path = url.split("/assistant-data/", 1)[1]
        if module in modules and (paths is None or path.startswith(paths)):
            waited.append((module, path, request.extensions["timeout"]["read"]))
            raise httpx.ReadTimeout("no answer")
        return services(request)
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(assistant_port, "client", lambda: http)
    return waited


async def test_a_module_that_hangs_holds_up_one_question_for_three_seconds_only(services, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(assistant_port.time, "monotonic", lambda: now[0])
    await assistant_port.refresh(port())
    waited = _hang(monkeypatch, services, "finance")
    for _ in range(3):
        got = await port().ask("schema")
        assert got["unavailable"] == ["finance"] and "vendor" in [e["name"] for e in got["entities"]]
    assert waited == [("finance", "schema", 3.0)]
    # Its own question fails at once meanwhile; another module's does not.
    with pytest.raises(assistant_port.DataUnavailable):
        await port().query({"entity": "payment_record"})
    assert len(waited) == 1
    now[0] += assistant_port._HUNG_SECONDS + 0.1
    await port().ask("schema")
    assert len(waited) == 2


async def test_epms_hanging_is_not_waited_for_by_the_others_questions(services, monkeypatch):
    await assistant_port.refresh(port())
    waited = _hang(monkeypatch, services, "epms")
    got = await port().ask("schema")
    assert got["unavailable"] == ["epms"] and "payment_record" in [e["name"] for e in got["entities"]]
    with pytest.raises(assistant_port.DataUnavailable):
        await port().ask("caller")
    assert waited == [("epms", "schema", 3.0)]


async def test_the_definitions_and_the_rule_book_are_not_waited_for(services, monkeypatch):
    waited = _hang(monkeypatch, services, "finance", "oa")
    await assistant_port.refresh(port())
    assert "payment_record" not in REGISTRY and "vendor" in REGISTRY
    assert (await port().ask("rule_book"))["missing"] == ["oa"]
    assert waited == [("finance", "definitions", 3.0), ("oa", "answer/rule_book", 3.0)]


async def test_one_slow_query_does_not_mark_its_module(services, monkeypatch):
    await assistant_port.refresh(port())
    services.answers[("finance", "query")] = {"rows": []}
    waited = _hang(monkeypatch, services, "finance", paths="query")
    with pytest.raises(assistant_port.QueryTimedOut):
        await port().query({"entity": "payment_record"})
    assert waited[0][2] > 3.0
    assert "unavailable" not in await port().ask("schema")


async def test_a_slow_answer_does_not_mark_its_module(services, monkeypatch):
    await assistant_port.refresh(port())
    _hang(monkeypatch, services, "budget", "oa", paths="answer/")
    for name in ("budget_variance", "rules_filled"):
        with pytest.raises(assistant_port.DataUnavailable):
            await port().ask(name)
    assert assistant_port._down_until == {}


async def test_refused_arguments_are_a_lookup_error_and_a_module_down_is_said(services):
    services.answers[("epms", "answer/gate")] = httpx.Response(422, json={"detail": "gate: no"})
    with pytest.raises(assistant_port.Refused):
        await port().ask("gate", number="x", context=None)
    services.down = {"budget"}
    with pytest.raises(assistant_port.DataUnavailable):
        await port().ask("report_lineage", report="x")


async def test_the_schema_is_every_modules_part_in_order_and_one_that_is_down_is_left_out(services):
    await assistant_port.refresh(port())
    services.asked.clear()
    got = await port().ask("schema")
    assert [e["name"] for e in got["entities"]] == list(REGISTRY)
    assert sorted(services.paths()) == ["schema"] * 5
    services.down = {"mdm"}
    assert "unavailable" not in got
    got = await port().ask("schema", app="epms")
    assert "material" not in [e["name"] for e in got["entities"]] and got["unavailable"] == ["mdm"]
    assert "schema?app=epms" in services.paths("epms")


async def test_a_module_that_is_back_is_offered_at_once(services):
    services.down = {"finance"}
    await assistant_port.refresh(port())
    got = await port().ask("schema")
    assert got["unavailable"] == ["finance"] and "payment_record" not in REGISTRY
    services.down = set()
    got = await port().ask("schema")
    assert "unavailable" not in got and [e["name"] for e in got["entities"]] == list(REGISTRY)
    assert "payment_record" in REGISTRY and assistant_port.owners()["payment_record"] == "finance"


async def test_the_book_is_the_services_own_and_says_whose_part_is_missing(services):
    got = await port().ask("rule_book")
    assert [a["label"] for a in got["areas"]] == ["OA", "PA"] and [m["id"] for m in got["matched"]] == ["oa_mileage"]
    assert "missing" not in got
    services.down = {"oa"}
    got = await port().ask("rule_book")
    assert got["missing"] == ["oa"] and [a["area"] for a in got["areas"]] == ["pa"]
    await rule_book.refresh(port())
    assert rule_book.area_keys() == ("pa",)


async def test_without_epms_oas_cards_are_found_and_its_own_rules_given(services):
    services.down = {"epms"}
    await rule_book.refresh(port())
    assert rule_book.area_keys() == ("oa",) and list(rule_book.current().matched) == ["oa_mileage"]
    services.answers[("oa", "answer/rules")] = {"areas": [{"area": "oa", "rules": []}], "unavailable": []}
    got = await port().ask("rules", areas=["pa", "oa"])
    assert [a["area"] for a in got["areas"]] == ["oa"] and got["unavailable"] == ["pa: the rules could not be read"]
    with pytest.raises(assistant_port.DataUnavailable):
        await port().ask("rules", areas=["pa"])


async def test_without_a_book_nothing_is_guessed(services):
    with pytest.raises(assistant_port.DataUnavailable):
        rule_book.current()


async def test_rules_are_asked_of_whoever_states_them(services):
    services.answers[("epms", "answer/rules")] = {"areas": [{"area": "pa", "rules": []}, {"area": "gr", "rules": []}], "unavailable": ["x"]}
    services.answers[("oa", "answer/rules")] = {"areas": [{"area": "oa", "rules": []}], "unavailable": []}
    got = await port().ask("rules", areas=["pa", "oa", "gr"])
    assert [a["area"] for a in got["areas"]] == ["pa", "oa", "gr"] and got["unavailable"] == ["x"]
    services.down = {"oa"}
    with pytest.raises(assistant_port.DataUnavailable):
        await port().ask("rules", areas=["oa"])
    got = await port().ask("rules", areas=["pa", "oa", "gr"])
    assert [a["area"] for a in got["areas"]] == ["pa", "gr"] and got["unavailable"] == ["x", "oa: the rules could not be read"]


# ── Its own ──────────────────────────────────────────────────────────────────

async def test_marked_is_the_callers_own_newest_first(services, db):
    me, other = uuid.uuid4(), uuid.uuid4()
    for who, q in ((me, "first"), (other, "theirs"), (me, "second")):
        db.add(AssistantSavedQuestion(user_id=who, question=q))
        await db.commit()
    assert await port(db=db, user={"sub": str(me)}).ask("marked") == ["second", "first"]
    assert await port(db=db, user={}).ask("marked") == []
    assert services.asked == []


async def test_usage_is_kept_here(services, db):
    me = uuid.uuid4()
    await port(db=db).ask("record_usage", user_id=me, stage="plan", model="m",
                          usage={"input_tokens": 5, "output_tokens": 6, "cache_read_input_tokens": 7})
    row = (await db.execute(select(AssistantUsage))).scalar_one()
    assert (row.user_id, row.stage, row.model, row.input_tokens, row.output_tokens, row.cache_read_tokens) == (
        me, "plan", "m", 5, 6, 7)
    assert services.asked == []
