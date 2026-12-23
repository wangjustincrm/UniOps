"""Sales' two trees through the platform's tree API (app/platform/tree_api.py): the customer groups and the places
(design step 3 P2, user 2026-12-01). What may sit where is app/core/customer_tree.py's; a node is matched as the
orders' filing matches it (services/customer_tree.key_of; a province by its code), so a node a person adds is the one
the next order finds, never a second of the same.

And an order's filing by a person (`OrderFiling`): the customer group and the place set by hand — an audited,
versioned write that the derivation then leaves (classified_by "person") — or given back to the derivation.
"""
from __future__ import annotations

from typing import Any, ClassVar

from sqlalchemy import select

from app.core.customer_tree import CHANNELS, COUNTRY, CUSTOMER_KINDS, PLACE_KINDS, PLACE_UNDER, PROVINCES, UNDER
from app.models.config import Partner
from app.models.customers import CustomerNode, Place
from app.models.orders import Order
from app.platform.authorization import requires
from app.platform.commands import check_version
from app.platform.errors import BusinessError, NotFound
from app.platform.services import Service
from app.platform.tree_api import TreeService
from app.services.config.customer_tree import file_order, get_or_create, key_of

# The page is System Admin's (menu and route on sales.config, user 2026-12-23); its reads stay on sales.read: Sales by group, Home and the Orders filters read the customer-group and place trees.
READ, CONFIG, OPERATE = "sales.read", "sales.config", "sales.order.operate"


class _SalesTree(TreeService):
    read_permission: ClassVar[str] = READ
    write_permission: ClassVar[str] = CONFIG

    def match_key_for(self, kind: str, name: str, code: str | None) -> str:
        if kind in ("province", "country") and code:
            return code.strip().lower()
        return key_of(name)

    async def _identity(self, kind: str, name: str | None, code: str | None, ref: str | None, parent: Any | None = None
                        ) -> dict[str, Any]:
        # A province or country named by its code: its name is the code's ("ON" → "Ontario") unless one is given.
        if kind == "province" and code and not name:
            name = PROVINCES.get(code)
        if kind == "country" and code == COUNTRY[0] and not name:
            name = COUNTRY[1]
        found = await super()._identity(kind, name, code, ref, parent)
        return {**found, "name": name}


class CustomerGroupService(_SalesTree):
    """The customer tree. A node a person adds is the one the orders' filing would find (services/customer_tree.py):
    a channel is never added (seeded, fixed keys); an account is a partner's (keyed by its code, the partner set),
    under its partner's channel; a location is a GLN's, its place the city it is under; a province is one of the 13
    by its code; a city, banner or store by its name.

    Banners are for a person to organise DCs: the filing cannot know a banner, so an order without a GLN is filed under
    its account (→ province → city), and a retail order with a GLN finds its DC wherever a person put it (under a
    banner too)."""
    model = CustomerNode
    under = UNDER
    kind_order = CUSTOMER_KINDS
    coded = {"province": frozenset(PROVINCES)}  # the 13: the filing finds a province by its code
    reserved = frozenset({"channel"})
    refs = {"account": "Partner", "location": "GLN"}

    async def _ref_options(self, kind: str) -> list[dict[str, str]] | None:
        if kind != "account":
            return None
        taken = select(CustomerNode.partner_code).where(CustomerNode.partner_code.is_not(None))
        rows = (await self.s.execute(select(Partner.code, Partner.name).where(Partner.code.not_in(taken)).order_by(Partner.name))).all()
        return [{"value": code, "label": f"{name} ({code})"} for code, name in rows]

    def _ref_fits(self, kind: str, ref: str | None, column: Any) -> None:
        limit = getattr(column.type, "length", None)
        if ref and limit and len(ref) > limit:
            raise BusinessError("tree.ref_too_long", f"A {self.refs[kind]} is at most {limit} characters", {"kind": kind, "max": limit},
                                status_code=422)

    async def _identity(self, kind: str, name: str | None, code: str | None, ref: str | None, parent: Any | None = None
                        ) -> dict[str, Any]:
        if kind == "account":
            self._ref_fits(kind, ref, Partner.__table__.c.code)
            partner = (await self.s.execute(select(Partner).where(Partner.code == ref))).scalar_one_or_none()
            if partner is None:
                raise BusinessError("tree.ref_unknown", f"No partner {ref}", {"kind": kind, "ref": ref}, status_code=422)
            channel = CHANNELS.get(partner.channel)
            if parent is None or channel is None or getattr(parent, "match_key", None) != channel[0]:
                raise BusinessError("tree.wrong_channel", f"{partner.name} is a {channel[1] if channel else partner.channel} partner: "
                                    "its account goes under that channel", {"kind": kind, "ref": ref,
                                    "channel": channel[0] if channel else None}, status_code=422)
            if (await self.s.execute(select(CustomerNode.id).where(CustomerNode.partner_code == ref))).first():
                raise BusinessError("tree.duplicate", f"{partner.name} has its account already", {"kind": kind, "ref": ref}, status_code=409)
            return {"match_key": key_of(partner.code), "partner_code": partner.code, "name": name or partner.name}
        if kind == "location":
            self._ref_fits(kind, ref, CustomerNode.__table__.c.gln)
            return {"match_key": key_of(ref or ""), "gln": ref, "name": name or ref, "place_id": await self._place_of(parent)}
        return await super()._identity(kind, name, code, ref, parent)

    async def _place_of(self, city: Any | None) -> int | None:
        """A location's place: the city it is under, in the geography tree (made there as the filing would)."""
        if city is None or getattr(city, "kind", None) != "city" or city.parent_id is None:
            return None
        province = await self.s.get(CustomerNode, city.parent_id)
        if province is None or not province.code:
            return None
        country = (await self.s.execute(select(Place).where(Place.parent_id.is_(None), Place.kind == "country"))).scalars().first()
        prov = (await self.s.execute(select(Place).where(Place.parent_id == country.id, Place.kind == "province",
                                                         Place.match_key == province.code.lower()))).scalar_one_or_none() if country else None
        if prov is None:
            return None
        return (await get_or_create(self.s, Place, prov.id, "city", city.name)).id


class PlaceService(_SalesTree):
    """Canada → province (one of the 13, by its code) → city (by its name): as the orders' filing finds them."""
    model = Place
    under = PLACE_UNDER
    kind_order = PLACE_KINDS
    coded = {"province": frozenset(PROVINCES), "country": frozenset({COUNTRY[0]})}
    reserved = frozenset({"country"})  # Canada is seeded


class OrderFiling(Service):
    """Who the order's customer is and where, set by a person (sales.order.operate) or given back to the derivation."""

    async def _order(self, order_id: int) -> Order:
        o = await self.s.get(Order, order_id, populate_existing=True)
        if o is None:
            raise NotFound("Order", order_id)
        return o

    @requires(OPERATE)
    async def set(self, order_id: int, version: int | None, customer_node_id: int | None, place_id: int | None) -> Order:
        o = await self._order(order_id)
        check_version(o, version, "this order")
        if customer_node_id is not None:
            node = await self.s.get(CustomerNode, customer_node_id)
            if node is None or not node.active:
                raise BusinessError("filing.node", "Choose an active customer group", {"customer_node_id": customer_node_id}, status_code=422)
        if place_id is not None:
            place = await self.s.get(Place, place_id)
            if place is None or not place.active or place.kind not in ("province", "city"):
                raise BusinessError("filing.place", "Choose an active province or city", {"place_id": place_id}, status_code=422)
        o.customer_node_id, o.place_id, o.classified_by = customer_node_id, place_id, "person"  # ORM: audited, versioned
        self.audit_reason("filed by hand")
        await self.s.flush()
        return o

    @requires(OPERATE)
    async def automatic(self, order_id: int, version: int | None) -> Order:
        """Given back to the derivation: filed again from the order, and kept up to date from now on."""
        o = await self._order(order_id)
        check_version(o, version, "this order")
        if o.classified_by == "person":
            o.classified_by = None  # an ORM write: audited, a new version
            self.audit_reason("filed automatically again")
            await self.s.flush()
        await file_order(self.s, o)
        await self.s.flush()
        return (await self.s.execute(select(Order).where(Order.id == order_id).execution_options(populate_existing=True))).scalar_one()
