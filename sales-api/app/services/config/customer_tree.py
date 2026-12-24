"""Filing an order under the customer tree and the geography tree, and its online buyer (design step 3, user
2026-12-01; the trees' rules are data in app/core/customer_tree.py).

From the order alone:
- account: the node that names the order's partner, made under the partner's channel the first time;
- a retailer's DC (ship_to.gln): the location node with that GLN wherever a person has put it; a new GLN is made under
  account → province → city;
- an online or manual order: account → province → city;
- place: Canada → province → city;
- the buyer (a Shopify order with an email): the customer with that email, made the first time.

Nodes are made only under known parents: a channel that is seeded, and a province among the 13
(`PROVINCES`) — an order whose province is unknown, missing or abroad stays at its account and gets no place. A city
is matched by its normalised name (`key_of`: accents, case and spaces do not count); its display name is the first
spelling seen. A node this makes says so (`auto_created`), for a person to review.

Get-or-create under concurrency: the tree's lock is taken, the node is looked for again under it, then made; the
unique index on (parent, kind, key) is the last line. A buyer is looked for and made under a lock on their email.

An order a person filed (`classified_by` "person") is never filed again here. The filing is derived bookkeeping, as a
tree's path is: written with one UPDATE of its three columns (no new version, no "updated by", no audit row, no record
event — the order's history shows people's changes, not this); a person's re-filing (P2) is an ordinary, audited write.
The writer runs in the transaction of the order's write, from its record event (`wire`), inside a savepoint: filing is
a convenience and never refuses an order — a failure is undone alone, logged (the order's id, never its contents),
and the order stays unfiled.

A buyer is found by their Shopify customer id first (an email can change), then by email; an id another row holds is
never given to a second one.
"""
from __future__ import annotations

import logging
import unicodedata
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, text, update

from app.core.customer_tree import CHANNELS, COUNTRY, PROVINCES
from app.models.config import Partner
from app.models.customers import Customer, CustomerNode, Place
from app.models.orders import Order
from app.platform.events import RecordCreated, RecordUpdated
from app.platform.data_filter import integrity
from app.platform.tree import add, lock_tree
from app.platform.uow import Savepoint

logger = logging.getLogger(__name__)
FILING = ("customer_node_id", "place_id", "customer_id")

# The order's fields its filing is derived from: a change of another field files nothing again.
DECIDES = frozenset({"partner_code", "ship_to", "contact", "bill_to"})


def key_of(name: str) -> str:
    """A name as it is matched: accents dropped, case folded, spaces collapsed ("  MONTRÉAL " → "montreal")."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c))
    return " ".join(plain.casefold().split())


def _text(d: Any, key: str) -> str | None:
    v = d.get(key) if isinstance(d, dict) else None
    return v.strip() if isinstance(v, str) and v.strip() else None


def province_of(ship_to: Any) -> str | None:
    """The province's code when it is one of the 13: given as a code (ON) or a name (Ontario); else None."""
    country = _text(ship_to, "country_code") or _text(ship_to, "country")
    if country and key_of(country) not in (key_of(COUNTRY[0]), key_of(COUNTRY[1])):
        return None
    value = _text(ship_to, "province_code") or _text(ship_to, "province")
    if value is None:
        return None
    if value.upper() in PROVINCES:
        return value.upper()
    by_name = {key_of(n): c for c, n in PROVINCES.items()}
    return by_name.get(key_of(value))


@dataclass
class Filing:
    customer_node_id: int | None
    place_id: int | None
    customer_id: int | None


async def _find(session, model: type, parent_id: int | None, kind: str, match_key: str):
    return (await session.execute(select(model).where(
        model.parent_id.is_(None) if parent_id is None else model.parent_id == parent_id,
        model.kind == kind, model.match_key == match_key))).scalar_one_or_none()


async def get_or_create(session, model: type, parent_id: int | None, kind: str, name: str, *, match_key: str | None = None,
                        **fields: Any):
    """The node of `kind` named `name` under `parent_id`, made (auto_created) when there is none. Under the tree's lock:
    two orders naming the same new city make it once. It sees every node (data_filter.integrity): a node the person may
    not see is still the one there — making a second would break the unique key (and say it exists)."""
    with integrity(session, "get-or-create finds the node whoever may see it"):
        return await _get_or_create(session, model, parent_id, kind, name, match_key=match_key, **fields)


async def _get_or_create(session, model: type, parent_id: int | None, kind: str, name: str, *, match_key: str | None,
                         **fields: Any):
    key = match_key or key_of(name)
    found = await _find(session, model, parent_id, kind, key)
    if found is not None:
        return found
    await lock_tree(session, model)
    found = await _find(session, model, parent_id, kind, key)  # again, under the lock: another may have made it
    if found is not None:
        return found
    return await add(session, model(kind=kind, name=name, match_key=key, auto_created=True, **fields), parent_id)


async def _account(session, partner_code: str):
    node = (await session.execute(select(CustomerNode).where(CustomerNode.partner_code == partner_code))).scalar_one_or_none()
    if node is not None:
        return node
    partner = (await session.execute(select(Partner).where(Partner.code == partner_code))).scalar_one_or_none()
    channel = CHANNELS.get(partner.channel) if partner is not None else None
    if channel is None:
        return None
    root = await _find(session, CustomerNode, None, "channel", channel[0])
    if root is None:  # channels are seeded (sales37): never made here
        return None
    name = partner.name[:CustomerNode.__table__.c.name.type.length].rstrip()  # a partner's name may be longer than a node's
    return await get_or_create(session, CustomerNode, root.id, "account", name, match_key=key_of(partner.code),
                               partner_code=partner.code)


async def _place(session, province: str | None, city: str | None):
    """Canada → province → city; the deepest known node (None: Canada is not seeded, or no known province)."""
    if province is None:
        return None
    country = await _find(session, Place, None, "country", key_of(COUNTRY[0]))
    prov = await _find(session, Place, country.id, "province", province.lower()) if country is not None else None
    if prov is None:  # the 13 are seeded (sales37): never made here
        return None
    if city is None:
        return prov
    return await get_or_create(session, Place, prov.id, "city", city)


async def _customer_node(session, account, province: str | None, city: str | None, gln: str | None, name: str | None,
                         place):
    if gln is not None:
        found = (await session.execute(select(CustomerNode).where(CustomerNode.gln == gln))).scalar_one_or_none()
        if found is not None:  # wherever a person has put it
            return found
    if account is None or province is None:
        return account
    prov = await get_or_create(session, CustomerNode, account.id, "province", PROVINCES[province],
                               match_key=province.lower(), code=province)
    if city is None:
        return prov
    city_node = await get_or_create(session, CustomerNode, prov.id, "city", city)
    if gln is None:
        return city_node
    await lock_tree(session, CustomerNode)
    found = (await session.execute(select(CustomerNode).where(CustomerNode.gln == gln))).scalar_one_or_none()
    if found is not None:
        return found
    return await add(session, CustomerNode(kind="location", name=name or city, match_key=key_of(gln), gln=gln,
                                           place_id=place.id if place is not None and place.kind == "city" else None,
                                           auto_created=True), city_node.id)


async def _lock(session, key: str) -> None:
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": key})


async def _buyer(session, order: Order):
    """The online buyer (a Shopify order with an email): found by Shopify customer id, else by email (case does not
    count), made the first time. Locks: the id first, then the email (always in that order: no two orders wait for
    each other)."""
    email = _text(order.contact, "email")
    if order.source_type != "SHOPIFY" or email is None:
        return None
    email_key = email.lower()
    raw_id = order.contact.get("customer_id") if isinstance(order.contact, dict) else None
    shopify_id = str(raw_id) if raw_id not in (None, "") else None
    customer = None
    if shopify_id is not None:
        await _lock(session, f"customer-id:{shopify_id}")
        customer = (await session.execute(select(Customer).where(Customer.shopify_customer_id == shopify_id))).scalar_one_or_none()
    if customer is None:
        await _lock(session, f"customer:{email_key}")
        customer = (await session.execute(select(Customer).where(func.lower(Customer.email) == email_key))).scalar_one_or_none()
    at = order.first_received_at
    if customer is None:
        customer = Customer(email=email_key, first_order_at=at, last_order_at=at)
        session.add(customer)
    name = _text(order.bill_to, "name") or _text(order.ship_to, "name")
    phone = _text(order.contact, "phone")
    if name and not customer.name:
        customer.name = name
    if phone and not customer.phone:
        customer.phone = phone
    if shopify_id and not customer.shopify_customer_id:
        held = (await session.execute(select(Customer.id).where(Customer.shopify_customer_id == shopify_id))).first()
        if held is None:  # never a second row with the same id
            customer.shopify_customer_id = shopify_id
    if at is not None:
        if customer.first_order_at is None or at < customer.first_order_at:
            customer.first_order_at = at
        if customer.last_order_at is None or at > customer.last_order_at:
            customer.last_order_at = at
    await session.flush()
    return customer


async def file_order(session, order: Order) -> Filing | None:
    """File `order` (its three columns set; classified_by "auto"); None, and nothing touched, when a person filed it.
    Bookkeeping: it sees every node, buyer and the order whatever the person who changed the order may see
    (data_filter.integrity)."""
    with integrity(session, "an order is filed under the nodes that are there, seen or not"):
        return await _file_order(session, order)


async def _file_order(session, order: Order) -> Filing | None:
    if order.classified_by == "person":
        return None
    ship_to = order.ship_to if isinstance(order.ship_to, dict) else {}
    province = province_of(ship_to)
    city = _text(ship_to, "city") if province is not None else None
    account = await _account(session, order.partner_code)
    place = await _place(session, province, city)
    node = await _customer_node(session, account, province, city, _text(ship_to, "gln"), _text(ship_to, "name"), place)
    buyer = await _buyer(session, order)
    filing = Filing(node.id if node else None, place.id if place else None, buyer.id if buyer else None)
    now = (order.customer_node_id, order.place_id, order.customer_id, order.classified_by)
    if now != (filing.customer_node_id, filing.place_id, filing.customer_id, "auto"):
        # Derived bookkeeping (as a tree's path): one UPDATE, no version, no "updated by", no audit, no event; never
        # over a person's filing, even one made meanwhile.
        await session.execute(
            update(Order).where(Order.id == order.id, Order.classified_by.is_distinct_from("person"))
            .values(customer_node_id=filing.customer_node_id, place_id=filing.place_id, customer_id=filing.customer_id,
                    classified_by="auto").execution_options(synchronize_session=False))
        session.expire(order, [*FILING, "classified_by"])
    return filing


async def on_order_event(event, uow) -> None:
    """An order made, or changed in what files it: file it (in the same transaction)."""
    if event.record_type != "sales.order":
        return
    if isinstance(event, RecordUpdated) and not (set(event.fields) & DECIDES):
        return
    if not isinstance(event, RecordCreated | RecordUpdated):
        return
    order_id = int(event.record_id)
    try:
        async with Savepoint.of(uow):  # its writes undone alone on a failure; the order's own stay
            order = await uow.session.get(Order, order_id)
            if order is not None:
                await file_order(uow.session, order)
    except Exception as e:  # noqa: BLE001 — filing never refuses an order: it stays unfiled ("Not classified")
        logger.warning("order %s not filed: %s", order_id, type(e).__name__)


async def seed(session) -> None:
    """The known parents sales37 seeds — the channels, Canada and its 13 provinces — made where missing (a test database,
    which is built from the models, not the migrations)."""
    for key, name in CHANNELS.values():
        if await _find(session, CustomerNode, None, "channel", key) is None:
            await add(session, CustomerNode(kind="channel", name=name, match_key=key))
    country = await _find(session, Place, None, "country", key_of(COUNTRY[0]))
    if country is None:
        country = await add(session, Place(kind="country", name=COUNTRY[1], code=COUNTRY[0], match_key=key_of(COUNTRY[0])))
    for code, name in PROVINCES.items():
        if await _find(session, Place, country.id, "province", code.lower()) is None:
            await add(session, Place(kind="province", name=name, code=code, match_key=code.lower()), country.id)


def wire(factory) -> None:
    """Files every order written through `factory`'s units of work (the app's, a test's)."""
    factory.handlers.on(RecordCreated, on_order_event)
    factory.handlers.on(RecordUpdated, on_order_event)
