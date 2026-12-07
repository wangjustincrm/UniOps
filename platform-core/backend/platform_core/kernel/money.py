"""Exact values (CORE_DESIGN §4.0, §4.1 Exact values): Decimal only, no cross-currency or cross-unit arithmetic."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Protocol

from .errors import BusinessError

ROUNDING = ROUND_HALF_UP  # the one rounding mode


@dataclass(frozen=True)
class Currency:
    code: str
    minor_units: int

    def __post_init__(self) -> None:
        if len(self.code) != 3 or not self.code.isalpha() or not self.code.isupper():
            raise ValueError("Currency.code is an ISO 4217 alpha-3 code")
        if not 0 <= self.minor_units <= 4:
            raise ValueError("Currency.minor_units must be 0..4")


ISO4217_SEED: tuple[Currency, ...] = (
    Currency("CAD", 2), Currency("USD", 2), Currency("EUR", 2), Currency("GBP", 2), Currency("CNY", 2),
    Currency("JPY", 0), Currency("CHF", 2), Currency("KWD", 3),
)


def _exact(value: object, what: str) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError(f"{what} must be Decimal or int, never float or bool")
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"{what} must be finite")
        return value
    raise TypeError(f"{what} must be Decimal or int")


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "amount", _exact(self.amount, "Money.amount"))
        if not self.currency or len(self.currency) != 3:
            raise ValueError("Money.currency is required (ISO 4217 code)")

    def _same(self, other: object) -> "Money":
        if not isinstance(other, Money):
            raise TypeError("Money arithmetic takes Money")
        if other.currency != self.currency:
            raise BusinessError("money.currency_mismatch", {"left": self.currency, "right": other.currency})
        return other

    def __add__(self, other: object) -> "Money":
        return Money(self.amount + self._same(other).amount, self.currency)

    def __sub__(self, other: object) -> "Money":
        return Money(self.amount - self._same(other).amount, self.currency)

    def __neg__(self) -> "Money":
        return Money(-self.amount, self.currency)

    def __mul__(self, factor: object) -> "Money":
        if isinstance(factor, Money):
            raise TypeError("Money * Money is undefined")
        return Money(self.amount * _exact(factor, "factor"), self.currency)

    __rmul__ = __mul__

    def __lt__(self, other: object) -> bool:
        return self.amount < self._same(other).amount

    def __le__(self, other: object) -> bool:
        return self.amount <= self._same(other).amount

    def __gt__(self, other: object) -> bool:
        return self.amount > self._same(other).amount

    def __ge__(self, other: object) -> bool:
        return self.amount >= self._same(other).amount


@dataclass(frozen=True)
class Quantity:
    value: Decimal
    unit: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", _exact(self.value, "Quantity.value"))
        if not self.unit:
            raise ValueError("Quantity.unit is required")

    def _same(self, other: object) -> "Quantity":
        if not isinstance(other, Quantity):
            raise TypeError("Quantity arithmetic takes Quantity")
        if other.unit != self.unit:
            raise BusinessError("quantity.unit_mismatch", {"left": self.unit, "right": other.unit})
        return other

    def __add__(self, other: object) -> "Quantity":
        return Quantity(self.value + self._same(other).value, self.unit)

    def __sub__(self, other: object) -> "Quantity":
        return Quantity(self.value - self._same(other).value, self.unit)

    def __neg__(self) -> "Quantity":
        return Quantity(-self.value, self.unit)

    def __mul__(self, factor: object) -> "Quantity":
        if isinstance(factor, Quantity):
            raise TypeError("Quantity * Quantity is undefined")
        return Quantity(self.value * _exact(factor, "factor"), self.unit)

    __rmul__ = __mul__


def quantize(value: Decimal, point: str, *, currency: Currency | None = None, places: int | None = None) -> Decimal:
    """Round HALF_UP at a declared point ("line", "total", ...), to the currency's minor units or to ``places``.

    The design signature has no ``places``; it is added so a non-money point has a scale (M0_NOTES.md).
    """
    if not point:
        raise ValueError("quantize needs the name of its declared rounding point")
    value = _exact(value, "value")
    if (currency is None) == (places is None):
        raise ValueError("quantize takes exactly one of currency= or places=")
    scale = currency.minor_units if currency is not None else places
    assert scale is not None
    return value.quantize(Decimal(1).scaleb(-scale), rounding=ROUNDING)


class UnitConverter(Protocol):
    """Supplied by a module; the core converts nothing. context = (record type, id)."""

    def convert(self, q: Quantity, to: str, *, context: tuple[str, str] | None = None) -> Quantity: ...
