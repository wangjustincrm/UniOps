"""ISS-0404 point 4: a line description over 200 characters (OA.md 2.2) is
refused with a message that says so. It used to reach the varchar(200) column
and fail as a 500, which the browser shows only as "Failed to fetch"."""
import uuid

from tests.conftest import _client, _make_token


def _body(description):
    return {"claim_type": "EXP", "submission_date": "2026-12-10", "currency": "CAD",
            "trip_items": [], "line_items": [{
                "line_number": 1, "expense_date": "2026-12-10", "description": description,
                "budget_account_id": str(uuid.uuid4()), "budget_account_code": "GA1",
                "budget_account_name": "Office", "total_amount": "10.00",
                "tax_amount": "0.00", "net_amount": "10.00"}]}


async def test_201_characters_are_refused_with_the_reason(test_engine):
    async with _client(_make_token("requester", str(uuid.uuid4()))) as c:
        r = await c.post("/api/v1/expenses", json=_body("x" * 201))
        assert r.status_code == 422, r.text
        assert "line 1: the description is 201 characters long, at most 200 are allowed" in r.text

        ok = await c.post("/api/v1/expenses", json=_body("x" * 200))
        assert ok.status_code == 201, ok.text
        r = await c.patch(f"/api/v1/expenses/{ok.json()['id']}",
                          json={"line_items": _body("x" * 301)["line_items"]})
        assert r.status_code == 422 and "301 characters" in r.text


async def test_a_refund_line_is_accepted(test_engine):
    """ISS-0390 point 2: negative lines are allowed (OA.md 2.2)."""
    body = _body("Returned item")
    body["line_items"][0].update(net_amount="-20.00", tax_amount="-2.60", total_amount="-22.60")
    async with _client(_make_token("requester", str(uuid.uuid4()))) as c:
        r = await c.post("/api/v1/expenses", json=body)
    assert r.status_code == 201, r.text
    assert float(r.json()["total_amount"]) == -22.60
