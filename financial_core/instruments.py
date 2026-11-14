"""Normalized identity and signed positions; contract terms remain specialized."""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any


class AssetClass(str, Enum):
    EQUITY = "equity"
    FUND = "fund"
    BOND = "bond"
    OPTION = "option"
    FUTURE = "future"
    FX = "fx"
    CASH = "cash"
    SWAP = "swap"
    CREDIT = "credit"
    STRUCTURED = "structured"


@dataclass(frozen=True)
class Instrument:
    identifier: str
    asset_class: AssetClass
    currency: str
    issuer: str = ""
    exchange: str = ""
    calendar: str = "unspecified"
    maturity: date | None = None
    underlying: str | None = None
    source: str = "manual"
    terms: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Position:
    instrument: Instrument
    quantity: Decimal
    multiplier: Decimal = Decimal("1")

    def market_value(self, price: Decimal) -> Decimal:
        return self.quantity*self.multiplier*price
