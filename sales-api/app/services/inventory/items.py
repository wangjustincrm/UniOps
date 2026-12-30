"""Item Master (FR-OB-02): items with their units, partner buyer parts, DC
routing — configuration screens on the platform's CrudService (P3)."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import exists, select

from app.domain.address import CA_POSTAL, CA_PROVINCES, postal_mismatch
from app.domain.config import ITEM_KINDS
from app.domain.items import check_units, factor, normalise_unit, titles_column, titles_list, units_text
from app.models.config import DcRouting, Item, ItemPartnerCode, ItemUnit, Partner
from app.platform.data_filter import integrity
from app.platform.errors import InvalidInput
from app.platform.query import FilterRule
from app.platform.record_types import Ref
from app.platform.repository import Repository
from app.platform.resource import Resource
from app.platform.services import CrudService
from app.platform.views import Preset
from app.schemas.items import (
    DcRoutingCreate, DcRoutingRead, DcRoutingUpdate, ItemCreate, ItemRead, ItemUpdate, PartnerCodeCreate,
    PartnerCodeRead, PartnerCodeUpdate, UnitRead,
)

# Items and Partner codes stay on sales.read: an item's own page reads the Items list (the client's byListField) and shows
# its partner codes, and the order forms look items up — only their menu items and list pages are the technical pages'
# (user 2026-12-23). Partner locations has no other reader: its API is gated too.
READ = "sales.read"
CONFIG = "sales.config"
OPERATIONS_READ = "sales.operations.read"


def _active_units(item: Item) -> list[dict[str, Any]]:
    return [{"unit": u.unit, "factor_ea": u.factor_ea, "shopify_titles": titles_list(u.shopify_titles)}
            for u in item.units if u.active]


def _unit_set(units: list[dict[str, Any]]) -> set[tuple[str, Decimal, str | None]]:
    return {(normalise_unit(u["unit"]), factor(u["factor_ea"]), titles_column(list(u.get("shopify_titles") or [])))
            for u in units}


WEIGHT_REQUIRED = "Required for an active item held in the warehouse: the 940 and 943 carry it."


def _require_weight(warehouse_held: bool, active: bool, weight: Decimal | None) -> None:
    """The user, 2026-12-04: a warehouse-held item has a gross weight. The 940 and 943 refuse a line without one
    (domain/edi), so without this the Item Master took the item and the order or transfer failed later
    (transfer 00110, CRMMARK004). An inactive item never ships, so deactivating one is not refused."""
    if warehouse_held and active and weight is None:
        raise InvalidInput("item.weight_required", WEIGHT_REQUIRED, {"field": "gross_weight_lb_per_ea"})


async def _require(session, model, column, value, field: str, what: str) -> None:
    if value is None:
        return
    found = (await session.execute(select(model.id).where(column == value).limit(1))).scalar_one_or_none()
    if found is None:
        raise InvalidInput(f"{what}.unknown", f"no {what.replace('_', ' ')} {value!r}", {"field": field})


class ItemRepository(Repository[Item]):
    model = Item
    search_fields = ("item_code", "description", "sku", "upc", "gtin")
    suggestable = ("item_code", "sku")
    list_fields = ("item_code", "description", "kind", "brand", "sku", "upc", "gtin", "gross_weight_lb_per_ea",
                   "warehouse_held", "active", "created_at", "updated_at")
    labels = {"sku": "SKU", "upc": "UPC", "gtin": "GTIN", "gross_weight_lb_per_ea": "Gross weight per EA (lb)",
              "warehouse_held": "Held in the warehouse", "units": "Units", "kind": "Kind", "brand": "Brand"}
    # Units (the user, 2026-12-01): "has unit X" — an active unit of the item (the row's units are its active ones). Filter
    # only: an item's units are a set, with no order to sort by.
    filterable = {"units": FilterRule(ItemUnit.unit, kind="text", ops=frozenset({"eq", "in"}),
                                      through=lambda c: exists().where(ItemUnit.item_code == Item.item_code, ItemUnit.active.is_(True), c))}
    default_sort = ("item_code",)
    groupable = ("kind", "brand", "warehouse_held", "active")
    enums = {"kind": ITEM_KINDS}  # a choice filter: Product, Marketing, Other
    presets = (Preset("active", "Active", {"filters": [{"field": "active", "op": "eq", "value": "true"}]}),
               Preset("inactive", "Inactive", {"filters": [{"field": "active", "op": "eq", "value": "false"}]}),
               Preset("all", "All"))


class ItemService(CrudService[Item, ItemRead, ItemCreate, ItemUpdate]):
    repo_cls = ItemRepository
    read_schema = ItemRead
    create_schema = ItemCreate
    update_schema = ItemUpdate
    read_permission = READ
    record_type = "sales.item"  # a page of its own (platform/record_types.py)
    resource = Resource(path="/config/items", tags=("items",), history=True)
    write_permission = CONFIG
    csv_key = "item_code"
    csv_columns = ("item_code", "description", "kind", "brand", "sku", "upc", "gtin", "gross_weight_lb_per_ea",
                   "warehouse_held", "units", "active")
    unique_constraints = {"sales_items_item_code_key": ("item.code_taken", "item_code")}

    def to_read(self, entity: Item) -> ItemRead:
        return ItemRead.model_validate(
            {**{k: getattr(entity, k) for k in ItemRead.model_fields if k != "units"},
             "units": [UnitRead(**u) for u in _active_units(entity)]})

    def csv_value(self, entity: Item, column: str) -> Any:
        return units_text(_active_units(entity)) if column == "units" else super().csv_value(entity, column)

    def _same(self, entity: Item, key: str, value: Any) -> bool:
        if key == "units":
            return _unit_set(_active_units(entity)) == _unit_set(value)
        return super()._same(entity, key, value)

    async def validate_create(self, data: ItemCreate) -> None:
        check_units(data.model_dump()["units"])
        _require_weight(data.warehouse_held, data.active, data.gross_weight_lb_per_ea)
        with integrity(self.uow.session, "an item code is taken whoever may see the item that has it"):
            taken = (await self.uow.session.execute(select(Item.item_code).where(Item.item_code == data.item_code))).scalar_one_or_none()
        if taken is not None:
            raise InvalidInput("item.code_taken", f"item {taken!r} already exists", {"field": "item_code"})

    async def before_update(self, entity: Item, changes: dict[str, Any]) -> None:
        if "units" in changes:
            check_units(changes["units"])
        _require_weight(changes.get("warehouse_held", entity.warehouse_held), changes.get("active", entity.active),
                        changes["gross_weight_lb_per_ea"] if "gross_weight_lb_per_ea" in changes
                        else entity.gross_weight_lb_per_ea)

    def build(self, values: dict[str, Any]) -> Item:
        units = values.pop("units")
        item = Item(**values)
        item.units = [ItemUnit(item_code=item.item_code, unit=normalise_unit(u["unit"]), factor_ea=factor(u["factor_ea"]),
                               shopify_titles=titles_column(list(u.get("shopify_titles") or [])), version=1, active=True)
                      for u in units]
        return item

    async def apply_changes(self, entity: Item, changes: dict[str, Any]) -> None:
        changes = dict(changes)
        units = changes.pop("units", None)
        await super().apply_changes(entity, changes)
        if units is None:
            return
        wanted = {normalise_unit(u["unit"]): (factor(u["factor_ea"]), titles_column(list(u.get("shopify_titles") or [])))
                  for u in units}
        by_unit = {u.unit: u for u in entity.units}
        for name, unit in by_unit.items():
            if name not in wanted and unit.active:
                unit.active = False  # never deleted: orders may refer to it (§13.1)
        for name, (f, titles) in wanted.items():
            unit = by_unit.get(name)
            if unit is None:
                entity.units.append(ItemUnit(item_code=entity.item_code, unit=name, factor_ea=f, shopify_titles=titles,
                                             version=1, active=True))
            else:
                if not unit.active:
                    unit.active = True
                if factor(unit.factor_ea) != f:
                    unit.factor_ea = f
                if unit.shopify_titles != titles:
                    unit.shopify_titles = titles


class PartnerCodeRepository(Repository[ItemPartnerCode]):
    model = ItemPartnerCode
    refs = {"item_code": Ref("sales.item")}
    search_fields = ("partner_code", "buyer_part", "item_code")
    list_fields = ("partner_code", "buyer_part", "item_code", "unit", "created_at", "updated_at")
    default_sort = ("partner_code", "buyer_part")
    groupable = ("partner_code", "item_code")
    presets = (Preset("all", "All"),)


class PartnerCodeService(CrudService[ItemPartnerCode, PartnerCodeRead, PartnerCodeCreate, PartnerCodeUpdate]):
    """FR-OB-02: a buyer part number belongs to one partner."""
    repo_cls = PartnerCodeRepository
    read_schema = PartnerCodeRead
    create_schema = PartnerCodeCreate
    update_schema = PartnerCodeUpdate
    read_permission = READ
    resource = Resource(path="/config/partner-codes", tags=("partner-codes",), history=True)
    write_permission = CONFIG
    csv_key = ("partner_code", "buyer_part")
    csv_columns = ("partner_code", "buyer_part", "item_code", "unit")
    unique_constraints = {"uq_sales_item_partner_codes_partner_part": ("partner_code.taken", "buyer_part")}

    async def validate_create(self, data: PartnerCodeCreate) -> None:
        s = self.uow.session
        await _require(s, Partner, Partner.code, data.partner_code, "partner_code", "partner")
        await _require(s, Item, Item.item_code, data.item_code, "item_code", "item")
        await _require_unit(s, data.item_code, data.unit)

    async def before_update(self, entity: ItemPartnerCode, changes: dict[str, Any]) -> None:
        await _require(self.uow.session, Item, Item.item_code, changes.get("item_code"), "item_code", "item")
        if "item_code" in changes or "unit" in changes:
            await _require_unit(self.uow.session, changes.get("item_code", entity.item_code), changes.get("unit", entity.unit))


async def _require_unit(session, item_code: str, unit: str | None) -> None:
    """A partner code's unit is one of its item's units (EA always is): never a factor guessed later."""
    if unit is None or unit == "EA":
        return
    found = (await session.execute(select(ItemUnit.id).where(ItemUnit.item_code == item_code, ItemUnit.unit == unit,
                                                             ItemUnit.active.is_(True)))).scalar_one_or_none()
    if found is None:
        raise InvalidInput("partner_code.unit_unknown", f"item {item_code} has no unit {unit}", {"field": "unit"})


_ADDRESS = ("address1", "city", "province", "zip")
_PLACE = ("name", "address1", "address2", "city", "province", "zip", "country")


class DcRoutingRepository(Repository[DcRouting]):
    model = DcRouting
    search_fields = ("partner_code", "ship_to_gln", "dc_number", "name", "address1", "city", "zip", "notes")
    list_fields = ("partner_code", "ship_to_gln", "dc_number", *_PLACE, "notes", "active", "created_at", "updated_at")
    labels = {"ship_to_gln": "Location code (GLN)", "dc_number": "DC number", "address1": "Address", "address2": "Address line 2",
              "zip": "Postal code"}
    default_sort = ("partner_code", "ship_to_gln")
    groupable = ("partner_code", "province", "active")
    presets = (Preset("active", "Active", {"filters": [{"field": "active", "op": "eq", "value": "true"}]}),
               Preset("inactive", "Inactive", {"filters": [{"field": "active", "op": "eq", "value": "false"}]}),
               Preset("all", "All"))


def _checked_location(row: dict[str, Any]) -> dict[str, Any]:
    """What a location must hold, over the whole row: a DC number, or an address the 940 can carry (the same rules as a
    manual order's ship-to, schemas/orders.py AddressIn). Answers the postal code and the country as they are kept."""
    if not any(row.get(k) for k in (*_ADDRESS, "address2")):
        if not row.get("dc_number"):
            raise InvalidInput("dc_routing.empty", "a DC number, or the address", {"field": "dc_number"})
        return {"country": None}  # a country alone says nothing
    for k in _ADDRESS:
        if not row.get(k):
            raise InvalidInput("dc_routing.address", "required with an address: the 940 needs the whole of it", {"field": k})
    country, code = row.get("country") or "CA", row["zip"]
    if country != "CA":
        return {"country": country, "zip": code}
    if row["province"] not in CA_PROVINCES:
        raise InvalidInput("dc_routing.province", "a Canadian province code (e.g. ON, QC)", {"field": "province"})
    if not CA_POSTAL.match(code):
        raise InvalidInput("dc_routing.zip", "a Canadian postal code: A1A 1A1", {"field": "zip"})
    plain = code.replace(" ", "")
    code = f"{plain[:3]} {plain[3:]}"
    if why := postal_mismatch(row["province"], code):
        raise InvalidInput("dc_routing.zip", f"the {why}", {"field": "zip"})
    return {"country": country, "zip": code}


class DcRoutingService(CrudService[DcRouting, DcRoutingRead, DcRoutingCreate, DcRoutingUpdate]):
    """FR-OB-03: DC routing references the partner directly. Since 2026-12-10 the page is Partner locations: a place holds
    its DC, its address or both. An order takes the address when it is received and at every Re-check
    (services/orders/orders.py); orders already sent are not touched."""
    repo_cls = DcRoutingRepository
    read_schema = DcRoutingRead
    create_schema = DcRoutingCreate
    update_schema = DcRoutingUpdate
    read_permission = OPERATIONS_READ
    resource = Resource(path="/config/dc-routing", tags=("dc-routing",), history=True)
    write_permission = CONFIG
    csv_key = ("partner_code", "ship_to_gln")
    csv_columns = ("partner_code", "ship_to_gln", "dc_number", *_PLACE, "notes", "active")
    unique_constraints = {"uq_sales_dc_routing_partner_gln": ("dc_routing.taken", "ship_to_gln")}

    async def validate_create(self, data: DcRoutingCreate) -> None:
        await _require(self.uow.session, Partner, Partner.code, data.partner_code, "partner_code", "partner")
        for k, v in _checked_location(data.model_dump()).items():
            setattr(data, k, v)

    async def before_update(self, entity: DcRouting, changes: dict[str, Any]) -> None:
        held = ("dc_number", *_PLACE)
        if set(held) & set(changes):
            changes.update(_checked_location({k: changes.get(k, getattr(entity, k)) for k in held}))
