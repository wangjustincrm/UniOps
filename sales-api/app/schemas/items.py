"""Item Master DTOs (design §3.1: sales_items, sales_item_units,
sales_item_partner_codes, sales_dc_routing). Shape only; rules in
app/domain/items.py and the services."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, model_validator

from app.domain.items import parse_units
from app.schemas.common import barcode, not_excel_number

Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50), AfterValidator(not_excel_number)]
Barcode = Annotated[str, StringConstraints(strip_whitespace=True, max_length=50), AfterValidator(barcode)]
# Checked as written, stored upper-case (`case` is CASE).
UnitName = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=20,
                                            pattern=r"^[A-Za-z0-9][A-Za-z0-9-]*$")]
Factor = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=4)]
Weight = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=4)]
Text = Annotated[str, StringConstraints(strip_whitespace=True)]
BuyerPart = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100), AfterValidator(not_excel_number)]


# app/domain/config.ITEM_KINDS (a test pins the two together).
ItemKind = Literal["PRODUCT", "MARKETING", "OTHER"]
# A new item's kind: a blank cell (CSV) or box is PRODUCT.
NewItemKind = Annotated[ItemKind, BeforeValidator(lambda v: "PRODUCT" if v is None or (isinstance(v, str) and not v.strip()) else v)]
# Free text; blank is none, so a cleared box or an empty CSV cell clears it.
Brand = Annotated[Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] | None,
                  BeforeValidator(lambda v: None if isinstance(v, str) and not v.strip() else v)]


# One Shopify variant title meaning the unit; `, ; [ ]` separate the units text.
ShopifyTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100,
                                                pattern=r"^[^,;\[\]]+$")]


class UnitIn(BaseModel):
    unit: UnitName
    factor_ea: Factor
    shopify_titles: list[ShopifyTitle] = []


def _units(v: Any) -> Any:
    """A list (API) or `EA=1; CASE=6` (CSV, form)."""
    return parse_units(v) if isinstance(v, str) else v


Units = Annotated[list[UnitIn], BeforeValidator(_units)]


class ItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_code: Code
    description: Text | None = None
    sku: Code | None = None
    upc: Barcode | None = None
    gtin: Barcode | None = None
    gross_weight_lb_per_ea: Weight | None = None
    warehouse_held: bool
    kind: NewItemKind = "PRODUCT"
    brand: Brand = None
    units: Units
    active: bool = True


class ItemUpdate(BaseModel):
    """`units` replaces the whole set (a unit left out is deactivated, never deleted). A blank kind (an empty CSV cell)
    leaves the kind as it is."""
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _blank_kind_unchanged(cls, data: Any) -> Any:
        if isinstance(data, dict) and "kind" in data and (data["kind"] is None or (isinstance(data["kind"], str) and not data["kind"].strip())):
            data = {k: v for k, v in data.items() if k != "kind"}
        return data

    description: Text | None = None
    sku: Code | None = None
    upc: Barcode | None = None
    gtin: Barcode | None = None
    gross_weight_lb_per_ea: Weight | None = None
    warehouse_held: bool = None  # type: ignore[assignment]
    kind: ItemKind = None  # type: ignore[assignment]
    brand: Brand = None
    units: Units = None  # type: ignore[assignment]
    active: bool = None  # type: ignore[assignment]


class UnitRead(BaseModel):
    unit: str
    factor_ea: Decimal
    shopify_titles: list[str] = []


class ItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    item_code: str
    description: str | None
    sku: str | None
    upc: str | None
    gtin: str | None
    gross_weight_lb_per_ea: Decimal | None
    warehouse_held: bool
    kind: str
    brand: str | None
    units: list[UnitRead] = []
    active: bool
    version: int
    created_at: datetime
    created_by_name: str
    updated_at: datetime | None
    updated_by_name: str | None


class PartnerCodeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    partner_code: Code
    buyer_part: BuyerPart
    item_code: Code
    # The unit this code is sold in (sales40: Amazon's case-of-6 listing → CASE); empty: the order line's own unit.
    unit: UnitName | None = None


class PartnerCodeUpdate(BaseModel):
    """The partner and buyer part are the key; the item and its unit change."""
    model_config = ConfigDict(extra="forbid")

    item_code: Code = None  # type: ignore[assignment]
    unit: UnitName | None = None


class PartnerCodeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    partner_code: str
    buyer_part: str
    item_code: str
    unit: str | None = None
    version: int
    created_at: datetime
    created_by_name: str
    updated_at: datetime | None
    updated_by_name: str | None


# ── partner locations: a place's DC, its address, or both ────────────────────
def _opt(max_length: int, *, upper: bool = False, min_length: int = 0) -> Any:
    """An optional text: blank is none, so a cleared box or an empty CSV cell clears it."""
    rule = StringConstraints(strip_whitespace=True, to_upper=upper, min_length=min_length, max_length=max_length)
    return Annotated[Annotated[str, rule] | None, BeforeValidator(lambda v: None if isinstance(v, str) and not v.strip() else v)]


DcNumber, PlaceName, AddressLine, City = _opt(50), _opt(255), _opt(255), _opt(100)
Province, PostalCode, Country = _opt(10, upper=True), _opt(20, upper=True), _opt(2, upper=True, min_length=2)


class _Location(BaseModel):
    """Shape only: a DC number or a whole address, the province and the postal code are checked by the service against
    the whole row (an update may send one of them alone)."""
    model_config = ConfigDict(extra="forbid")

    dc_number: DcNumber = None
    name: PlaceName = None
    address1: AddressLine = None
    address2: AddressLine = None
    city: City = None
    province: Province = None
    zip: PostalCode = None
    country: Country = None
    notes: Text | None = None


class DcRoutingCreate(_Location):
    partner_code: Code
    ship_to_gln: Code
    active: bool = True


class DcRoutingUpdate(_Location):
    active: bool = None  # type: ignore[assignment]


class DcRoutingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    partner_code: str
    ship_to_gln: str
    dc_number: str | None
    name: str | None
    address1: str | None
    address2: str | None
    city: str | None
    province: str | None
    zip: str | None
    country: str | None
    notes: str | None
    active: bool
    version: int
    created_at: datetime
    created_by_name: str
    updated_at: datetime | None
    updated_by_name: str | None
