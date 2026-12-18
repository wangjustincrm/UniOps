"""ISS-0438: an email order whose email EPMS could not send (ISS-0386,
vendor_email_failed_at) is never said to have been sent, and the not-sent
record can be asked for ("which POs' order emails were not sent?")."""
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from jose import jwt
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.po import PurchaseOrder
from app.models.vendor import Vendor
from app.services import answer_facts, assistant_port, fact_replies

FAILED = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)


def _user(client) -> dict:
    token = client.headers["Authorization"].split()[1]
    return jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])


def _factory(test_engine):
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


async def _email_pos(test_engine, uid, tag):
    """Three email orders: sent, not sent, and sent again after a failure."""
    async with _factory(test_engine)() as db:
        v = Vendor(code=f"V-{tag}", name=f"Mail Vendor {tag}", category="Services",
                   contact_name="A", contact_email="a@t.test")
        db.add(v)
        await db.flush()

        def po(n, **kw):
            return PurchaseOrder(number=f"PO-MAIL-{n}-{tag}", title="t", type=2, vendor_id=v.id,
                                 vendor_name=v.name, total=Decimal("100"), subtotal=Decimal("100"),
                                 created_by=uid, status="issued", place_order_method="email",
                                 place_order_email_to="buy@vendor.test", placed_at=FAILED, **kw)
        db.add_all([po("SENT"),
                    po("FAILED", vendor_email_failed_at=FAILED,
                       vendor_email_error="SMTP 550 mailbox unavailable"),
                    po("RESENT")])     # Resend Email cleared its mark
        await db.commit()


def _row(n, tag, **kw):
    return {"number": f"PO-MAIL-{n}-{tag}", "status": "issued", "place_order_method": "email",
            "place_order_email_to": "buy@vendor.test", "placed_at": FAILED.isoformat(), **kw}


def test_a_failed_order_email_is_never_said_to_be_sent():
    en, zh = answer_facts.how_placed_sentences([_row(
        "FAILED", "x", vendor_email_failed_at=FAILED.isoformat(),
        vendor_email_error="SMTP 550 mailbox unavailable")])
    assert "could not be sent" in en[0] and "SMTP 550" in en[0] and "Resend Email" in en[0]
    assert "was sent to" not in en[0]
    assert "没有发出去" in zh[0] and "Resend Email" in zh[0] and "已于" not in zh[0]


def test_a_sent_order_email_reads_as_before():
    en, zh = answer_facts.how_placed_sentences([_row("SENT", "x", vendor_email_failed_at=None)])
    assert "EPMS records that the order email was sent to buy@vendor.test" in en[0]
    assert "发送到" in zh[0]


def test_the_placement_reply_says_the_email_was_not_sent():
    facts = {"found": True, "number": "PO-MAIL-FAILED-x", "status": "issued", "method": "email",
             "email_to": "buy@vendor.test", "reference": None, "placed_at": FAILED.isoformat(),
             "email_failed_at": FAILED.isoformat(), "email_error": "SMTP 550",
             "issue_event_at": None, "issued": True, "issuer_name": "Pat", "issuer_role_label": None}
    en, zh = fact_replies.placement_sentences(facts)
    assert en.startswith("PO-MAIL-FAILED-x was placed by email by Pat on ")
    assert "could not be sent" in en and "was sent to" not in en
    assert "邮件下单" in zh and "没有发出去" in zh
    en, zh = fact_replies._sent_sentences(facts)
    assert "could not be sent" in en and "没有发出去" in zh


async def test_the_placement_facts_carry_the_not_sent_record(test_engine, admin_client):
    tag = uuid.uuid4().hex[:6]
    user = _user(admin_client)
    await _email_pos(test_engine, uuid.UUID(user["sub"]), tag)
    token = admin_client.headers["Authorization"].split()[1]
    async with _factory(test_engine)() as db:
        port = assistant_port.DirectPort(db, None, user, token)
        failed = await port.ask("placement", number=f"PO-MAIL-FAILED-{tag}")
        resent = await port.ask("placement", number=f"PO-MAIL-RESENT-{tag}")
    assert failed["email_failed_at"] and failed["email_error"] == "SMTP 550 mailbox unavailable"
    assert resent["email_failed_at"] is None and resent["email_error"] is None
    assert "could not be sent" in fact_replies.placement_sentences(failed)[0]
    assert "was sent to" in fact_replies.placement_sentences(resent)[0]


async def test_pos_whose_order_email_was_not_sent_can_be_listed(test_engine, admin_client):
    from app.core.access_scope import build_scope
    from app.services import controlled_query as cq

    tag = uuid.uuid4().hex[:6]
    user = _user(admin_client)
    await _email_pos(test_engine, uuid.UUID(user["sub"]), tag)
    async with _factory(test_engine)() as db:
        scope = await build_scope(db, {"sub": user["sub"], "role": "system_admin"})
        await db.commit()
        out = await cq.execute(db, {
            "entity": "purchase_order", "select": ["number", "vendor_email_error"],
            "where": [{"field": "number", "op": "like", "value": tag},
                      {"field": "vendor_email_failed_at", "op": "ne", "value": None}]}, scope)
        await db.rollback()
    assert out["rows"] == [{"number": f"PO-MAIL-FAILED-{tag}",
                            "vendor_email_error": "SMTP 550 mailbox unavailable"}]
