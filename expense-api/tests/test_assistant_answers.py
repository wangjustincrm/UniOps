"""What OA answers for the assistant: its rule cards (app/services/assistant_answers.py)."""
import json
import re
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, func, select

from app.core.config import settings
from app.models.policy import ExpensePolicyConfig
from app.services import assistant_answers
from tests.conftest import _client, _make_token

URL = "/api/v1/assistant-data/answer/"
EPMS_COPY = Path(__file__).resolve().parents[2] / "epms-api/app/knowledge/rules/oa.yaml"
CARDS = assistant_answers.RULES.areas["oa"].cards
DERIVED = {c["id"]: c["derive"] for c in CARDS if c["provenance"] == "derived"}


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "assistant_answers_enabled", True)


@pytest.fixture
def epms(monkeypatch):
    """EPMS's two values, and who asked for them."""
    asked = []

    async def values(name, token):
        asked.append((name, token))
        return {"oa_reminder": {"hours": 24},
                "oa_email_policy": {f"approve_{t}": "sent at once" for t in ("exp", "mil", "trv", "tra")}}[name]
    monkeypatch.setattr(assistant_answers, "_epms_values", values)
    return asked


@pytest.fixture
async def policy(db_session):
    await db_session.execute(delete(ExpensePolicyConfig))
    db_session.add(ExpensePolicyConfig(
        meal_breakfast_limit="11.10", meal_lunch_limit="22.20", meal_dinner_limit="33.30",
        meal_incidental_limit="4.4", mileage_rate_per_km="0.7251", max_km_per_claim=12345))
    await db_session.commit()
    yield
    await db_session.execute(delete(ExpensePolicyConfig))
    await db_session.commit()


# ── What exists ──────────────────────────────────────────────────────────────

def test_exactly_these_are_served_and_none_needs_a_scope():
    assert {n: (f.remote, f.scoped) for n, f in assistant_answers.ANSWERS.served.items()} == {
        "rule_book": (True, False), "rules": (True, False), "rules_filled": (True, False), "process": (True, False),
        # AST-067 (OA calculations) and AST-OI-12 (custom forms), Cassie 2026-12-02.
        "oa_policy": (True, False), "custom_forms": (True, False), "custom_form_process": (True, False)}


def test_off_by_default():
    assert type(settings).model_fields["assistant_answers_enabled"].default is False


async def test_off_it_is_not_there(admin_client):
    assert (await admin_client.post(URL + "rule_book", json={})).status_code == 404


async def test_needs_an_access_token(client, enabled):
    assert (await client.post(URL + "rule_book", json={})).status_code in (401, 403)
    async with _client(_make_token("requester", token_type="refresh")) as c:
        assert (await c.post(URL + "rule_book", json={})).status_code == 401


@pytest.mark.parametrize("name", ["nope", "_rules", "_oa_policy", "rule_values", "rule_says", "__class__"])
async def test_nothing_else_is_there(admin_client, enabled, name):
    assert (await admin_client.post(URL + name, json={})).status_code == 404


@pytest.mark.parametrize("name,body", [
    ("rules", {}), ("rules", {"areas": "oa"}), ("rules", {"areas": ["x"] * 101}), ("rules", {"areas": ["oa"], "user": 1}),
    ("rules_filled", {}), ("rules_filled", {"ids": [1]}), ("rules_filled", {"ids": ["no_such_card"]}),
    ("rule_book", {"scope": {}}), ("process", {}), ("process", {"doc_type": "pr"}), ("process", {"doc_type": "../x"}),
])
async def test_wrong_arguments_are_refused(admin_client, enabled, name, body):
    assert (await admin_client.post(URL + name, json=body)).status_code == 422


# ── The cards ────────────────────────────────────────────────────────────────

async def test_the_book_is_the_same_for_everyone_and_holds_no_rule(admin_client, requester_client, enabled):
    said = [(await c.post(URL + "rule_book", json={})).json() for c in (admin_client, requester_client)]
    assert said[0] == said[1]
    book = said[0]
    assert [a["area"] for a in book["areas"]] == ["oa"]
    assert [m["id"] for m in book["matched"]] == [c["id"] for c in CARDS] and len(CARDS) == 31
    assert {m["area"] for m in book["matched"]} == {"oa"}
    # EPMS is asked for these, so OA may hold none (epms-api services/assistant_port).
    assert book["said_when"] == book["verdicts"] == []
    text = json.dumps(book)
    for word in ("enforced_in", "provenance", "tests/"):
        assert word not in text


async def test_the_cards_with_their_settings(requester_client, enabled, policy, epms):
    r = await requester_client.post(URL + "rules", json={"areas": ["oa", "oa", "pa"]})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["unavailable"] == [] and [a["area"] for a in out["areas"]] == ["oa"]
    rules = {x["id"]: x["answer"] for x in out["areas"][0]["rules"]}
    assert list(rules) == [c["id"] for c in CARDS]
    assert not [i for i, a in rules.items() if re.search(r"\{[a-z_]+\}", a)]
    figures = " ".join(rules[i] for i, d in DERIVED.items() if d == "oa_policy")
    for figure in ("11.10", "22.20", "33.30", "4.40", "0.73", "12,345"):
        assert figure in figures, figure
    token = requester_client.headers["Authorization"].split()[1]
    assert sorted(epms) == [("oa_email_policy", token), ("oa_reminder", token)]


async def test_filled_gives_the_cards_asked_for_in_their_order(requester_client, enabled, policy, epms):
    ids = [CARDS[3]["id"], *DERIVED, CARDS[0]["id"]]
    filled, missing = (await requester_client.post(URL + "rules_filled", json={"ids": ids})).json()
    assert [f["id"] for f in filled] == ids and missing == []
    assert filled[0]["answer"] == " ".join(CARDS[3]["answer"].split())


async def test_without_a_policy_row_its_cards_are_named_and_none_is_added(
        requester_client, enabled, epms, db_session):
    await db_session.execute(delete(ExpensePolicyConfig))
    await db_session.commit()
    filled, missing = (await requester_client.post(URL + "rules_filled", json={"ids": list(DERIVED)})).json()
    assert missing == [i for i, d in DERIVED.items() if d == "oa_policy"]
    assert [f["id"] for f in filled] == [i for i, d in DERIVED.items() if d != "oa_policy"]
    assert (await db_session.execute(select(func.count()).select_from(ExpensePolicyConfig))).scalar() == 0


async def test_with_epms_down_its_two_cards_are_named(requester_client, enabled, policy, monkeypatch):
    monkeypatch.setattr(settings, "epms_api_url", "http://127.0.0.1:9/api/v1")
    filled, missing = (await requester_client.post(URL + "rules_filled", json={"ids": list(DERIVED)})).json()
    assert missing == [i for i, d in DERIVED.items() if d in assistant_answers._EPMS_VALUES]
    assert all(c.get("fallback") for c in CARDS if c["provenance"] == "derived")


def test_every_value_a_card_names_can_be_read():
    assert set(DERIVED.values()) == {"oa_policy", *assistant_answers._EPMS_VALUES}


@pytest.mark.skipif(not EPMS_COPY.exists(), reason="epms-api is not mounted")
def test_the_copy_epms_still_has_is_this_one():
    assert EPMS_COPY.read_text(encoding="utf-8") == (assistant_answers.RULES.directory / "oa.yaml").read_text(encoding="utf-8")


# ── The approval chains ──────────────────────────────────────────────────────

@pytest.fixture
def engine(monkeypatch):
    """approval-api, as it answers GET /workflows/{type}."""
    asked, answers = [], {}

    def handler(request):
        asked.append((str(request.url), request.headers["authorization"]))
        got = answers.get("next")
        if isinstance(got, Exception):
            raise got
        return got or httpx.Response(200, json={"doc_type": "exp", "steps": [
            {"role": "dept_manager", "label": "Department Manager"},
            {"role": "gm_or_opm", "label": "", "conditional": True, "condition": "over 5,000"}]})
    real = httpx.AsyncClient
    monkeypatch.setattr(assistant_answers.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler)))
    return asked, answers


async def test_a_chain_is_the_engines_under_the_callers_token(requester_client, enabled, engine):
    r = await requester_client.post(URL + "process", json={"doc_type": "exp"})
    assert r.status_code == 200, r.text
    assert r.json() == {"doc_type": "exp", "label": "Expense Claim", "steps_available": True, "steps": [
        {"index": 1, "role": "dept_manager", "label": "Department Manager", "conditional": False, "condition": None},
        {"index": 2, "role": "gm_or_opm", "label": "Gm Or Opm", "conditional": True, "condition": "over 5,000"}]}
    assert engine[0] == [(f"{settings.approval_engine_url}/workflows/exp", requester_client.headers["Authorization"])]


@pytest.mark.parametrize("bad,why", [
    (httpx.Response(400, json={"detail": "x"}), "refused"), (httpx.Response(503), "unreachable"),
    (httpx.Response(200, text="not json"), "unreachable"),
    (httpx.ConnectError("refused"), "unreachable"), (httpx.ReadTimeout("slow"), "unreachable")])
async def test_a_chain_that_cannot_be_read_is_said_to_be(requester_client, enabled, engine, bad, why):
    """… and whether asking again may help (ISS-0284)."""
    engine[1]["next"] = bad
    r = await requester_client.post(URL + "process", json={"doc_type": "tra"})
    assert r.status_code == 200
    assert r.json() == {"doc_type": "tra", "label": "Travel Application", "steps": [], "steps_available": False,
                        "steps_unavailable": why}


async def test_a_custom_form_chain_has_its_name(requester_client, enabled, engine):
    r = await requester_client.post(URL + "process", json={"doc_type": "cfm"})
    assert r.json()["label"] == "Custom Form"


# ── The cards in Chinese (ISS-0285: no model translates them) ────────────────

def test_every_card_is_written_in_chinese_with_the_same_settings():
    for c in CARDS:
        assert c.get("title_zh") and c.get("answer_zh"), c["id"]
        assert set(re.findall(r"\{([a-z_]+?)(?:_zh)?\}", c["answer_zh"])) == set(
            re.findall(r"\{([a-z_]+)\}", c["answer"])), c["id"]
        if c["provenance"] == "derived":
            assert c.get("fallback_zh") and "{" not in c["fallback_zh"], c["id"]


async def test_filled_gives_the_chinese_text_with_its_settings(requester_client, enabled, policy, monkeypatch):
    async def values(name, token):
        return {"oa_reminder": {"hours": 24}, "oa_email_policy": {
            **{f"approve_{t}": "no email" for t in ("exp", "mil", "trv", "tra")},
            **{f"approve_{t}_zh": "不发邮件" for t in ("exp", "mil", "trv", "tra")}}}[name]
    monkeypatch.setattr(assistant_answers, "_epms_values", values)
    filled, missing = (await requester_client.post(URL + "rules_filled", json={
        "ids": [c["id"] for c in CARDS]})).json()
    assert missing == [] and all(f["answer_zh"] for f in filled)
    said = " ".join(f["answer_zh"] for f in filled)
    assert "早餐 11.10、午餐 22.20" in said and "过去 24 小时内" in said and "一般费用报销单，不发邮件" in said
    assert not re.search(r"\{[a-z_]+\}", said)


async def test_an_epms_without_the_chinese_words_leaves_the_english(requester_client, enabled, policy, epms):
    """EPMS not updated yet: its values have no _zh, and the card still stands."""
    (got,), missing = (await requester_client.post(
        URL + "rules_filled", json={"ids": ["oa_task_emails"]})).json()
    assert missing == [] and "sends sent at once" in got["answer"] and "answer_zh" not in got


# ── Custom forms (OA CFM-003; PRD draft AST-OI-12, Cassie 2026-12-02) ────────

@pytest.fixture
async def forms(db_session):
    from app.models.custom_form import CustomFormDefinition
    db_session.add_all([
        CustomFormDefinition(code="TRAINING", name="Training Request", field_schema=[]),
        CustomFormDefinition(code="OLDFORM", name="Old Form", field_schema=[], is_active=False)])
    await db_session.commit()
    yield
    await db_session.execute(delete(CustomFormDefinition).where(
        CustomFormDefinition.code.in_(["TRAINING", "OLDFORM"])))
    await db_session.commit()


async def test_only_active_custom_forms_are_listed(requester_client, enabled, forms):
    r = await requester_client.post(URL + "custom_forms", json={})
    assert r.status_code == 200, r.text
    names = [f["name"] for f in r.json()["forms"]]
    assert "Training Request" in names and "Old Form" not in names


async def test_a_form_with_its_own_chain(requester_client, enabled, forms, engine):
    engine[1]["next"] = httpx.Response(200, json={"doc_type": "cfm_training", "own_chain": True, "steps": [
        {"role": "finance_manager", "label": "Finance Manager"}]})
    r = await requester_client.post(URL + "custom_form_process", json={"code": "training"})
    body = r.json()
    assert body["found"] is True and body["name"] == "Training Request" and body["own_chain"] is True
    assert [s["label"] for s in body["steps"]] == ["Finance Manager"]
    assert engine[0][0][0] == f"{settings.approval_engine_url}/workflows/cfm_training"


async def test_a_form_without_one_says_the_default_runs(requester_client, enabled, forms, engine):
    engine[1]["next"] = httpx.Response(200, json={"doc_type": "cfm_training", "own_chain": False, "steps": [
        {"role": "dept_manager", "label": "Department Manager"}]})
    body = (await requester_client.post(URL + "custom_form_process", json={"code": "TRAINING"})).json()
    assert body["own_chain"] is False and body["steps_available"] is True


@pytest.mark.parametrize("code", ["OLDFORM", "NOPE"])
async def test_an_inactive_or_unknown_form_is_not_found_and_the_engine_is_not_asked(
        requester_client, enabled, forms, engine, code):
    body = (await requester_client.post(URL + "custom_form_process", json={"code": code})).json()
    assert body == {"found": False, "code": code}
    assert engine[0] == []


async def test_a_form_chain_that_cannot_be_read_is_said_to_be(requester_client, enabled, forms, engine):
    engine[1]["next"] = httpx.Response(503)
    body = (await requester_client.post(URL + "custom_form_process", json={"code": "TRAINING"})).json()
    assert body["steps_available"] is False and body["steps_unavailable"] == "unreachable"
