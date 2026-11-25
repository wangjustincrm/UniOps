"""What the assistant's brain holds for itself, read from the services: the rule book
(services/rule_book.py) and the definitions of the entities (before step 3.8)."""
import dataclasses
import json
from pathlib import Path

import httpx
import pytest
from uniops_assistant_query.rules import merged
from uniops_assistant_query.schema import definitions, entity_of

from app.api.v1.assistant_data import OWN_ENTITIES
from app.core.ontology import REGISTRY
from app.services import assistant_port, oa_guide, rule_book, rule_registry, rule_verdicts
from tests.test_assistant_port_http import _answering, _port

RULE_BOOK = "/api/v1/assistant-data/answer/rule_book"
DEFINITIONS = "/api/v1/assistant-data/definitions"


@pytest.fixture
def nothing_read(monkeypatch):
    monkeypatch.setattr(rule_book, "_book", None)
    monkeypatch.setattr(rule_book, "_read_at", 0.0)


class _Port:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), 0

    async def ask(self, name, **args):
        assert (name, args) == ("rule_book", {})
        self.asked += 1
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


# ── The rule book ────────────────────────────────────────────────────────────

def test_the_book_is_plain_data_and_holds_no_rule():
    raw = rule_registry.book()
    assert json.loads(json.dumps(raw)) == raw
    assert set(raw) == {"areas", "said_when", "verdicts", "matched"}
    text = json.dumps(raw)
    for _area, card in rule_registry.all_cards():
        answer = " ".join((card.get("answer") or "").split())
        assert len(answer) < 80 or answer not in text, card["id"]
    for word in ("enforced_in", "provenance", "tests/"):
        assert word not in text


def test_the_book_says_everything_in_the_registrys_order(nothing_read):
    cards = [c for _a, c in rule_registry.all_cards()]
    assert json.loads(json.dumps(merged([rule_registry.book()]))) == rule_registry.book()
    assert [(p.pattern, rid) for p, rid in rule_book.current().said_when] == [
        (p, c["id"]) for c in cards for p in c.get("said_when") or ()]
    assert rule_book.catalogue() == rule_registry.catalogue()
    assert rule_book.area_keys() == rule_registry.area_keys()
    declared = rule_registry.verdicts()
    assert [v.id for v in rule_verdicts.verdicts()] == [v["id"] for v in declared]
    for v, raw in zip(rule_verdicts.verdicts(), declared):
        assert dataclasses.asdict(v) == {**{k: x for k, x in raw.items() if k != "test"},
                                         "asks": tuple(tuple(g) for g in raw["asks"]),
                                         "unless": tuple(raw["unless"]), "drops": tuple(raw["drops"])}
    oa = rule_registry.areas()["oa"].cards
    assert list(rule_book.current().matched) == [c["id"] for c in oa]
    for c in oa:
        got = rule_book.current().matched[c["id"]]
        assert [p.pattern for p in got["match"]] == list(c.get("match") or ())
        assert got["title"] == (c.get("title") or c["id"])
    assert oa_guide.titles() == [c.get("title") or c["id"] for c in oa]


async def test_the_book_is_read_once_and_kept(nothing_read, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(rule_book.time, "monotonic", lambda: now[0])
    port = _Port({**rule_registry.book(), "areas": [{"area": "x", "label": "X", "covers": ""}]})
    await rule_book.refresh(port)
    await rule_book.refresh(port)
    assert port.asked == 1 and rule_book.area_keys() == ("x",)
    now[0] += rule_book._KEPT_SECONDS + 1
    await rule_book.refresh(port)
    assert port.asked == 2


async def test_a_book_that_cannot_be_read_leaves_the_last_one(nothing_read, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(rule_book.time, "monotonic", lambda: now[0])
    down = assistant_port.DataUnavailable("epms")
    with pytest.raises(assistant_port.DataUnavailable):
        await rule_book.refresh(_Port(down))
    port = _Port(rule_registry.book(), down)
    await rule_book.refresh(port)
    now[0] += rule_book._KEPT_SECONDS + 1
    await rule_book.refresh(port)
    assert port.asked == 2 and rule_book.area_keys() == rule_registry.area_keys()


async def test_a_book_without_a_services_part_is_soon_read_again(nothing_read, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(rule_book.time, "monotonic", lambda: now[0])
    whole = rule_registry.book()
    partial = {**{k: [x for x in v if x["area"] != "oa"] for k, v in whole.items()}, "missing": ["oa"]}
    port = _Port(partial, whole, partial)
    await rule_book.refresh(port)
    # OA's questions are not answered "no rule": its rules could not be read.
    with pytest.raises(assistant_port.DataUnavailable):
        oa_guide.pick("Do I need a receipt for a mileage claim?")
    assert rule_book.current().said_when and "oa" not in rule_book.area_keys()
    now[0] += rule_book._PARTIAL_KEPT_SECONDS + 1
    await rule_book.refresh(port)
    assert oa_guide.pick("Do I need a receipt for a mileage claim?") and "oa" in rule_book.area_keys()
    # A whole one is not replaced by a partial one.
    now[0] += rule_book._KEPT_SECONDS + 1
    await rule_book.refresh(port)
    assert port.asked == 3 and "oa" in rule_book.area_keys()


async def test_the_book_is_the_same_for_everyone(admin_client, requester_client, monkeypatch):
    from app.core.config import settings

    assert (await admin_client.post(RULE_BOOK, json={})).status_code == 404
    monkeypatch.setattr(settings, "ASSISTANT_ANSWERS_ENABLED", True)
    said = [(await c.post(RULE_BOOK, json={})).json() for c in (admin_client, requester_client)]
    assert said[0] == said[1] == rule_registry.book()


# ── OA's rules are stated by OA ──────────────────────────────────────────────

OA_FILE = Path(__file__).resolve().parents[2] / "expense-api/app/knowledge/rules/oa.yaml"


def _only(book, oa):
    return {k: [x for x in v if (x["area"] == "oa") is oa] for k, v in book.items()}


def _services(monkeypatch, oa_down=False):
    """EPMS and OA as the port sees them; returns what each was asked."""
    asked = []
    # OA's own, told apart from the copy EPMS still has.
    oa_book = _only(rule_registry.book(), True)
    oa_book["matched"][0]["title"] = "stated by OA"

    def handler(request):
        url, name = str(request.url), str(request.url).rsplit("/", 1)[1]
        module = "oa" if ":8006/api/v1/" in url else "epms"
        body = json.loads(request.content or b"{}")
        asked.append((module, name, body))
        if module == "oa" and oa_down:
            return httpx.Response(503)
        if name == "rule_book":
            return httpx.Response(200, json=oa_book if module == "oa" else rule_registry.book())
        if name == "rules":
            return httpx.Response(200, json={"areas": [{"area": a, "label": module, "rules": []} for a in body["areas"]],
                                             "unavailable": [f"{module} x"]})
        return httpx.Response(200, json=[[], []])
    _answering(monkeypatch, handler)
    return asked


async def test_the_book_is_put_together_from_the_services_in_the_same_order(monkeypatch):
    asked = _services(monkeypatch)
    got = await _port().ask("rule_book")
    assert [(m, n) for m, n, _b in asked] == [("epms", "rule_book"), ("oa", "rule_book")]
    whole = rule_registry.book()
    whole["matched"][0]["title"] = "stated by OA"
    assert got == whole


async def test_rules_are_asked_of_whoever_states_them_in_the_order_asked(monkeypatch):
    asked = _services(monkeypatch)
    got = await _port().ask("rules", areas=["pa", "oa", "gr", "pa"])
    assert asked == [("epms", "rules", {"areas": ["pa", "gr"]}), ("oa", "rules", {"areas": ["oa"]})]
    assert [(a["area"], a["label"]) for a in got["areas"]] == [("pa", "epms"), ("oa", "oa"), ("gr", "epms")]
    assert got["unavailable"] == ["epms x", "oa x"]
    asked.clear()
    await _port().ask("rules", areas=["oa"])
    await _port().ask("rules_filled", ids=["oa_currency"])
    assert asked == [("oa", "rules", {"areas": ["oa"]}), ("oa", "rules_filled", {"ids": ["oa_currency"]})]


async def test_oa_being_down_is_said_and_costs_only_oa(monkeypatch):
    _services(monkeypatch, oa_down=True)
    got = await _port().ask("rule_book")
    assert got["missing"] == ["oa"]
    assert {k: v for k, v in got.items() if k != "missing"} == _only(rule_registry.book(), False)
    said = await _port().ask("rules", areas=["pa", "oa"])
    assert [a["area"] for a in said["areas"]] == ["pa"]
    assert said["unavailable"] == ["epms x", "oa: the rules could not be read"]
    with pytest.raises(assistant_port.DataUnavailable):
        await _port().ask("rules_filled", ids=["oa_currency"])


def test_oas_cards_are_only_ever_found_by_their_patterns():
    """The parts only EPMS is asked for (rule_says, rule_values) hold nothing of OA's."""
    assert not [c["id"] for c in rule_registry.areas()["oa"].cards if c.get("said_when") or c.get("also_in")]
    assert not [v["id"] for v in rule_registry.verdicts() if v["area"] == "oa"]
    assert not [c["id"] for a, c in rule_registry.all_cards() if a != "oa" and "oa" in (c.get("also_in") or [])]


@pytest.mark.skipif(not OA_FILE.exists(), reason="expense-api is not mounted")
def test_the_copy_here_is_oas_own():
    assert OA_FILE.read_text(encoding="utf-8") == (rule_registry.RULES_DIR / "oa.yaml").read_text(encoding="utf-8")


# ── The definitions ──────────────────────────────────────────────────────────

def test_an_entity_read_back_is_the_declared_one_without_its_data():
    raw = json.loads(json.dumps(definitions()))["entities"]
    assert [e["name"] for e in raw] == list(REGISTRY)
    for e in raw:
        was = REGISTRY[e["name"]]
        assert entity_of(e) == dataclasses.replace(
            was, model=None, perm_key=(), apply_scope=None,
            links={n: dataclasses.replace(ln, local="", remote="") for n, ln in was.links.items()}), e["name"]


async def test_definitions_name_no_table_no_column_and_need_a_login(client, requester_client):
    assert (await client.get(DEFINITIONS)).status_code in (401, 403)
    r = await requester_client.get(DEFINITIONS)
    assert r.status_code == 200
    assert {e["name"] for e in r.json()["entities"]} == OWN_ENTITIES
    for e in r.json()["entities"]:
        assert not {"model", "perm_key", "apply_scope"} & set(e)
        assert all(set(ln) == {"target", "cardinality", "label"} for ln in e["links"].values())


# ── What may be queried, over HTTP ───────────────────────────────────────────

async def test_the_schema_is_every_modules_part_in_the_registrys_order(monkeypatch):
    asked = []

    def handler(request):
        asked.append((request.method, str(request.url), request.headers["authorization"]))
        module = next(m for m in ("finance", "mdm", "8011", "8007", "8000") if m in str(request.url))
        names = {"finance": ["payment_record"], "mdm": [], "8011": [], "8007": ["budget_plan"],
                 "8000": ["purchase_request", "vendor"]}[module]
        return httpx.Response(200, json={"entities": [{"name": n} for n in names]})
    _answering(monkeypatch, handler)
    got = [e["name"] for e in (await _port("abc").ask("schema"))["entities"]]
    assert got == [n for n in REGISTRY if n in {"payment_record", "budget_plan", "purchase_request", "vendor"}]
    assert "unavailable" not in await _port("abc").ask("schema")
    asked = asked[:5]
    assert len(asked) == 5 and all(m == "GET" and url.endswith("/assistant-data/schema") and t == "Bearer abc"
                                   for m, url, t in asked)


async def test_a_module_that_is_down_is_left_out_but_not_epms(monkeypatch):
    def down(*bad):
        def handler(request):
            if any(b in str(request.url) for b in bad):
                return httpx.Response(500)
            return httpx.Response(200, json={"entities": [{"name": "vendor"}]} if ":8000" in str(request.url)
                                  else {"entities": []})
        return handler
    _answering(monkeypatch, down("finance", "8007"))
    assert await _port().ask("schema") == {"entities": [{"name": "vendor"}], "unavailable": ["budget", "finance"]}
    _answering(monkeypatch, down(":8000"))
    with pytest.raises(assistant_port.DataUnavailable):
        await _port().ask("schema")
