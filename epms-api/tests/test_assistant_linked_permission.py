"""ISS-0288 (PRD AST-002): a link leads only to what the caller may see. Checked where the
query runs, for every link in the ontology, in every part of a query a link can be in."""
import pytest
import sqlalchemy as sa
from jose import jwt
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.access_scope import build_scope
from app.core.config import settings
from app.core.ontology import REGISTRY, SIGNED_IN, may_view
from app.services import controlled_query as cq
from uniops_assistant_query import schema as described


def _keys(entity) -> set[str]:
    return set(entity.perm_key) - {SIGNED_IN}


# Every link whose far side asks for something its near side does not give, except the
# ones declared open.
CROSSING = [(e.name, name) for e in REGISTRY.values() for name, link in e.links.items()
            if not set(REGISTRY[link.target].perm_key) & ({SIGNED_IN} | _keys(e)) and not link.open]
OPEN = {(e.name, name) for e in REGISTRY.values() for name, link in e.links.items() if link.open}

# The far sides a link may be open to: what a budget or a ledger line is booked to, named
# as the Budget Dashboard and the Finance pages show it to the same people.
REFERENCE = {"cost_center", "department", "budget_account"}


def test_only_the_declared_crossings_are_open():
    assert OPEN == {("budget_plan", "cost_centre"), ("budget_ledger_entry", "cost_centre"),
                    ("journal_voucher_line", "cost_centre"), ("journal_voucher_line", "department"),
                    ("journal_voucher_line", "budget_account")}
    assert {REGISTRY[REGISTRY[s].links[n].target].name for s, n in OPEN} <= REFERENCE


@pytest.mark.parametrize("source,link", sorted(OPEN))
async def test_an_open_link_still_names_what_the_row_is_booked_to(ask, source, link):
    """The budget scope snapshot and the budget and finance pages read the cost centre's
    code this way, for people who hold no View System Settings."""
    for part, query in _uses(source, link).items():
        try:
            out = await ask(query, _keys(REGISTRY[source]))
        except sa.exc.ProgrammingError as exc:
            assert "does not exist" in str(exc), part
            continue
        assert out["denied"] is False, part


def _uses(source: str, link: str) -> dict[str, dict]:
    """A query that walks the link, for each part of a query it can be in."""
    ln = REGISTRY[source].links[link]
    far = REGISTRY[ln.target]
    field = next(n for n, f in far.fields.items() if f.kind in ("text", "enum", "money", "int"))
    name = f"{link}.{field}"
    filtered = {"entity": source, "metrics": ["count"], "where": [{"field": name, "op": "ne", "value": None}]}
    if ln.cardinality == "one_to_many":
        return {"where": filtered, "where none": {**filtered, "where": [{"field": name, "op": "eq", "value": None}]}}
    own = next(iter(REGISTRY[source].fields))
    return {"where": filtered, "select": {"entity": source, "select": [own, name]},
            "group_by": {"entity": source, "group_by": [name], "metrics": ["count"]},
            "order_by": {"entity": source, "select": [own], "order_by": {"field": name}}}


@pytest.fixture
async def ask(test_engine, admin_client):
    """Run a query as an administrator's scope, with only these permission keys."""
    payload = jwt.decode(admin_client.headers["Authorization"].split()[1], settings.JWT_SECRET_KEY,
                         algorithms=[settings.JWT_ALGORITHM])

    async def run(query: dict, keys: set[str]) -> dict:
        async with async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)() as db:
            scope = await build_scope(db, payload)
            return await cq.execute(db, query, {**scope, "perms": dict.fromkeys(keys, True)})
    return run


def test_there_are_links_to_check():
    assert ("payment_application", "payments") in CROSSING or len(CROSSING) > 3, CROSSING


@pytest.mark.parametrize("source,link", CROSSING)
async def test_without_its_permission_the_far_side_is_refused_everywhere(ask, source, link):
    target = REGISTRY[REGISTRY[source].links[link].target]
    for part, query in _uses(source, link).items():
        with pytest.raises(cq.QueryRejected, match="no permission to view"):
            await ask(query, _keys(REGISTRY[source]))
        assert not may_view(target, dict.fromkeys(_keys(REGISTRY[source]), True)), part


@pytest.mark.parametrize("source,link", CROSSING)
async def test_with_both_permissions_it_is_walked_as_before(ask, source, link):
    target = REGISTRY[REGISTRY[source].links[link].target]
    for part, query in _uses(source, link).items():
        try:
            out = await ask(query, _keys(REGISTRY[source]) | _keys(target))
        except sa.exc.ProgrammingError as exc:
            # Finance's, MRP's ... own tables are not all in this test database.
            assert "does not exist" in str(exc), part
            continue
        assert out["denied"] is False, part


@pytest.mark.parametrize("source,link", CROSSING)
async def test_what_is_refused_was_not_offered_to_the_planner_either(source, link, test_engine):
    async with async_sessionmaker(test_engine, class_=AsyncSession)() as db:
        offered = (await described.describe(db, {"perms": dict.fromkeys(_keys(REGISTRY[source]), True)},
                                            only={source}))["entities"]
    assert [e["name"] for e in offered] == [source] and link not in offered[0]["links"]


async def test_the_payments_of_a_pa_cannot_be_read_by_trying_amounts(requester_client, admin_client):
    """The case of the issue, through the endpoint."""
    for field in ("amount", "payment_date"):
        query = {"entity": "payment_application", "metrics": ["count"],
                 "where": [{"field": f"payments.{field}", "op": "gte", "value": 1 if field == "amount" else "2026-01-01"}]}
        r = await requester_client.post("/api/v1/assistant/query", json=query)
        assert r.status_code == 422 and "no permission to view" in r.text, r.text
        r = await requester_client.post("/api/v1/assistant/export", json=query)
        assert r.status_code == 422, r.text


async def test_the_links_of_ones_own_documents_still_work(requester_client):
    for query in ({"entity": "purchase_order", "select": ["number", "originating_pr.department_name"]},
                  {"entity": "payment_application", "select": ["pa_number", "order.number"]},
                  {"entity": "invoice", "select": ["internal_ref", "order.number"]},
                  {"entity": "purchase_order", "metrics": ["count"],
                   "where": [{"field": "invoices.status", "op": "eq", "value": "matched"}]}):
        r = await requester_client.post("/api/v1/assistant/query", json=query)
        assert r.status_code == 200 and r.json()["denied"] is False, (query, r.text)


def test_no_default_of_an_entity_walks_a_link_its_own_permission_does_not_open():
    """Such a default would make the whole entity unusable for the people it is for."""
    for e in REGISTRY.values():
        for field in filter(None, (e.default_filter and e.default_filter[0], e.amount_excludes and e.amount_excludes[0])):
            current = e
            for step in field.split(".")[:-1]:
                current = REGISTRY[current.links[step].target]
                assert set(current.perm_key) & ({SIGNED_IN} | _keys(e)), (e.name, field)

