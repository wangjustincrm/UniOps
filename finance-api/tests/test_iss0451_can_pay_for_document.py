"""GET /payments/can-pay?doc_kind=&doc_id= answers for one document with the
executor's own self_payment rule, and says why (ISS-0451).

The EPMS PA page showed Mark as Processed to the PA's creator, and the payment
was then refused: "You created this PA — another payment officer must pay it."
"""
import uuid

from app.models.mirrors import SodRule
from tests.test_payment_execute import _claim, _pa, _token, client  # noqa: F401


async def _can_pay(client, params, user_id, role="payment_officer"):  # noqa: F811
    r = await client.get("/finance/v1/payments/can-pay", params=params,
                         headers={"Authorization": f"Bearer {_token(role, user_id)}"})
    assert r.status_code == 200, r.text
    return r.json()


async def test_creator_is_told_why_they_cannot_pay_their_pa(client, db_session):  # noqa: F811
    db_session.add(SodRule(rule_code="self_payment", name="self payment", enabled=True))
    me = str(uuid.uuid4())
    pa = _pa()
    pa.created_by = uuid.UUID(me)
    db_session.add(pa)
    await db_session.flush()

    body = await _can_pay(client, {"doc_kind": "pa", "doc_id": str(pa.id)}, me)

    assert body == {"can_pay": False,
                    "reason": "You created this PA — another payment officer must pay it."}


async def test_another_payment_officer_may_pay_it(client, db_session):  # noqa: F811
    db_session.add(SodRule(rule_code="self_payment", name="self payment", enabled=True))
    pa = _pa()
    db_session.add(pa)
    await db_session.flush()

    assert await _can_pay(client, {"doc_kind": "pa", "doc_id": str(pa.id)},
                          str(uuid.uuid4())) == {"can_pay": True}


async def test_claimant_is_told_why_for_their_own_claim(client, db_session):  # noqa: F811
    db_session.add(SodRule(rule_code="self_payment", name="self payment", enabled=True))
    me = str(uuid.uuid4())
    claim = _claim()
    claim.employee_id = uuid.UUID(me)
    db_session.add(claim)
    await db_session.flush()

    body = await _can_pay(client, {"doc_kind": "expense", "doc_id": str(claim.id)}, me)

    assert body["can_pay"] is False
    assert body["reason"] == "This is your own expense claim — another payment officer must pay it."


async def test_rule_off_lets_the_creator_pay(client, db_session):  # noqa: F811
    db_session.add(SodRule(rule_code="self_payment", name="self payment", enabled=False))
    me = str(uuid.uuid4())
    pa = _pa()
    pa.created_by = uuid.UUID(me)
    db_session.add(pa)
    await db_session.flush()

    assert await _can_pay(client, {"doc_kind": "pa", "doc_id": str(pa.id)}, me) == {"can_pay": True}


async def test_without_a_document_the_answer_is_unchanged(client, db_session):  # noqa: F811
    assert await _can_pay(client, {}, str(uuid.uuid4())) == {"can_pay": True}
    assert await _can_pay(client, {}, str(uuid.uuid4()), role="requester") == {"can_pay": False}
