from typing import Literal
from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, HttpUrl

from finding_alphas.adapters.providers import LEI_SHAPE
from finding_alphas.market_data.models import symbol_key
from finding_alphas.research.valuation import LEGACY_MIN_SIMULATIONS, MAX_SIMULATIONS, MIN_SIMULATIONS


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class InstrumentRequest(Body):
    symbol: str = Field(min_length=1,max_length=25)

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls,value):
        return symbol_key(value)


class ResearchRequest(InstrumentRequest):
    discount_rate: float = Field(default=.095,ge=.02,le=.50)
    terminal_growth: float = Field(default=.025,ge=-.05,le=.06)
    years: int = Field(default=7,ge=3,le=15)
    simulations: int = Field(default=MIN_SIMULATIONS, ge=LEGACY_MIN_SIMULATIONS, le=MAX_SIMULATIONS)
    discount_mode: Literal["AUTO","SCENARIO"] = "AUTO"
    equity_risk_premium: float = Field(default=.05,ge=.01,le=.15)
    country_risk_premium: float = Field(default=0,ge=0,le=.15)

    @field_validator("symbol")
    @classmethod
    def normalize_lei(cls, value: str) -> str:
        return "LEI."+value if LEI_SHAPE.fullmatch(value) else value


class ListingSearch(Body):
    q: str = Field(min_length=1,max_length=100)


class PortfolioPanel(Body):
    symbols: list[str] = Field(min_length=1,max_length=12)
    span: Literal["1y","2y","5y"] = "2y"

    @field_validator("symbols")
    @classmethod
    def validate_symbols(cls,values):
        symbols = [symbol_key(v) for v in values]
        if len(symbols)!=len(set(symbols)):
            raise ValueError("Los símbolos deben ser distintos.")
        return symbols


class ReplayRequest(PortfolioPanel):
    lookback: int = Field(default=20,ge=2,le=200)
    top_n: int = Field(default=1,ge=1,le=12)
    cost_bps: float = Field(default=5,ge=0,le=500)


class MatrixRequest(PortfolioPanel):
    weights: list[float] = Field(min_length=1,max_length=12)


class WarrantRequest(Body):
    spot: float = Field(gt=0,le=1e9)
    strike: float = Field(gt=0,le=1e9)
    years: float = Field(gt=.001,le=20)
    volatility: float = Field(ge=.005,le=4)
    rate: float = Field(default=.035,ge=-.10,le=.50)
    dividend: float = Field(default=0,ge=0,le=.8)
    side: Literal["CALL","PUT"] = "CALL"
    exercise: Literal["EUROPEAN","AMERICAN"] = "EUROPEAN"
    parity: float = Field(default=1,gt=0,le=100_000)
    fx: float = Field(default=1,gt=0,le=10_000)
    bid: float | None = Field(default=None,ge=0,le=1e9)
    ask: float | None = Field(default=None,ge=0,le=1e9)


class EnableRequest(Body):
    enabled: bool


class QuantModeRequest(Body):
    neural: bool = True


class NotificationReadRequest(Body):
    ids: list[str] = Field(min_length=1,max_length=200)


class EmailNotificationSettings(Body):
    enabled: bool = False
    host: str = Field(min_length=1,max_length=253)
    port: Literal[465,587] = 465
    username: str = Field(max_length=254)
    password: str = Field(default="",max_length=500)
    recipient: str = Field(min_length=3,max_length=254)
    sender: str = Field(min_length=3,max_length=254)


class AlphaPipelineRequest(Body):
    budget: Literal[32,64,128,256] = 128
    graph: bool = True


class QuantIntegrationsRequest(Body):
    finrl: bool = False
    tradingview_symbol: str | None = Field(default=None,max_length=60,pattern=r"^[A-Z0-9_]+:[A-Z0-9_.!/-]+$")
    book_symbol: str | None = Field(default=None,max_length=25,pattern=r"^[A-Z0-9]{2,12}-[A-Z0-9]{2,12}$")


class FinancialModelsRequest(Body):
    engines: list[Literal["qlib","kronos","tsfm","finbert","fingpt","finer"]] = Field(
        default=["qlib","kronos","tsfm","finbert","fingpt","finer"],min_length=1,max_length=6)
    symbols: list[str] | None = Field(default=None,max_length=8)

    @field_validator("symbols")
    @classmethod
    def model_symbols(cls,values):
        return list(dict.fromkeys(symbol_key(v) for v in values)) if values is not None else None


class DividendPayment(Body):
    accrual_id: str = Field(min_length=1,max_length=200)
    payment_at: datetime
    gross_eur_cents: int = Field(ge=0,le=10**15)
    source: HttpUrl

    @field_validator("payment_at")
    @classmethod
    def aware_payment(cls,value):
        if value.tzinfo is None:
            raise ValueError("El pago requiere fecha con zona horaria.")
        return value


class PaperExit(InstrumentRequest):
    units: int = Field(ge=1,le=2_000_000_000)
    request_id: UUID


class PaperScheduledBuy(InstrumentRequest):
    session_date: date
    maximum_cents: int = Field(ge=1,le=10**12)
    minimum_cents: int | None = Field(default=None,ge=1,le=10**12)
    units: int | None = Field(default=None,ge=1,le=2_000_000_000)
    target_position: bool = False
    request_id: UUID
