"""Pydantic schemas shared by the FastAPI service."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class PipelineRunRequest(BaseModel):
    """Inputs accepted by the alpha research pipeline."""

    symbols: list[str] = Field(default_factory=lambda: ["AAPL", "MSFT", "NVDA", "AMZN"])
    start_date: str = "2024-01-01"
    end_date: str | None = None
    provider: Literal["yahoo", "yfinance", "synthetic"] = "yahoo"
    allow_synthetic_fallback: bool = False
    lookback: int = Field(default=10, ge=2, le=252)
    horizon: int = Field(default=1, ge=1, le=60)
    top_n: int = Field(default=2, ge=1, le=100)
    cost_bps: float = Field(default=5.0, ge=0.0, le=500.0)

    @field_validator("symbols")
    @classmethod
    def normalize_symbols(cls, value: list[str]) -> list[str]:
        symbols = [item.strip().upper() for item in value if item and item.strip()]
        unique = list(dict.fromkeys(symbols))
        if not unique:
            raise ValueError("At least one symbol is required")
        return unique


class PipelineRunResponse(BaseModel):
    status: Literal["ok"]
    result: dict[str, Any]


class JobResponse(BaseModel):
    id: str
    status: Literal["queued", "running", "completed", "failed"]
    request: dict[str, Any]
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None
    result: dict[str, Any] | None = None


class ExtractPayload(BaseModel):
    """Flexible payload accepted by n8n/Yahoo valuation ingests."""

    model_config = ConfigDict(extra="allow")

    ticker: str = "AAPL"
    company: str | None = None
    revenue: float | None = None
    totalRevenue: float | None = None
    cash: float | None = None
    totalCash: float | None = None
    debt: float | None = None
    totalDebt: float | None = None
    marketCap: float | None = None
    beta: float | None = None
    price: float | None = None
    currentPrice: float | None = None
    sharesOutstanding: float | None = None


def model_to_dict(model: BaseModel) -> dict[str, Any]:
    """Return a plain dict for Pydantic v2 models."""

    return model.model_dump()
