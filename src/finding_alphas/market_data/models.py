from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import math
import re


def symbol_key(value: str) -> str:
    symbol = value.upper().strip()
    if not re.fullmatch(r"[A-Z0-9^][A-Z0-9.^=\-]{0,24}", symbol):
        raise ValueError("Símbolo no válido.")
    return symbol


def number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (float, int, str, Decimal)):
        return None
    try:
        result = float(value)
    except (ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def decimal(value, *, positive=False) -> Decimal:
    try:
        result = Decimal(str(value))
    except (ValueError, InvalidOperation):
        raise ValueError("Importe inválido.") from None
    if not result.is_finite() or abs(result) > Decimal("1e18") or positive and result <= 0:
        raise ValueError("Importe fuera de rango.")
    return result


@dataclass(frozen=True)
class Quote:
    symbol: str
    price: Decimal
    currency: str
    observed_at: datetime
    source: str
    provider: str
    price_basis: str
    retrieved_at: datetime
    session_open: bool | None = None
    session_end: datetime | None = None
    session_start: datetime | None = None
    exchange_timezone: str | None = None
    last_regular_close_date: str | None = None
    trade_matches_daily_bar: bool = False

    def document(self):
        return asdict(self) | {
            "price": str(self.price), "observed_at": self.observed_at.isoformat(),
            "retrieved_at": self.retrieved_at.isoformat(),
            "session_end": self.session_end.isoformat() if self.session_end else None,
            "session_start":self.session_start.isoformat() if self.session_start else None,
        }


@dataclass(frozen=True)
class Observation:
    metric: str
    value: float
    currency: str
    period_end: date
    period_start: date | None
    published_on: date | None
    source: str
    accession: str | None
    taxonomy: str
    tag: str

    def document(self):
        return asdict(self) | {
            "period_end": self.period_end.isoformat(),
            "period_start": self.period_start.isoformat() if self.period_start else None,
            "published_on": self.published_on.isoformat() if self.published_on else None,
        }
