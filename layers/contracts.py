"""Versioned, provenance-aware contracts for the layer pipeline."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
import math
from config.valuation import ValuationConfig
from valuation.models import DCFAssumptions


@dataclass
class LayerResult:
    layer: int
    name: str
    status: str = "OK"
    confidence: float = 0.
    target_price: float | None = None
    metrics: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    methodology: str = ""

    def __post_init__(self):
        if self.status not in {"OK", "SKIPPED", "ERROR"} or not math.isfinite(self.confidence) or not 0 <= self.confidence <= 1:
            raise ValueError("Invalid layer status/confidence")
        if self.target_price is not None and not math.isfinite(self.target_price):
            raise ValueError("Finite target required")

    @classmethod
    def skipped(cls, layer, name, reason):
        return cls(layer, name, "SKIPPED", warnings=[reason])


@dataclass
class AnalysisContext:
    assumptions: DCFAssumptions
    config: ValuationConfig = field(default_factory=ValuationConfig)
    data: dict[str, Any] = field(default_factory=dict)
    results: dict[int, LayerResult] = field(default_factory=dict)
    observed_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    data_quality: float = 1.
    source: str = "manual analyst inputs"
    mode: str = "research"

    def __post_init__(self):
        if not math.isfinite(self.data_quality) or not 0 <= self.data_quality <= 1:
            raise ValueError("Data quality must be in [0,1]")
        if self.assumptions.market_price <= 0 or self.assumptions.shares_basic <= 0:
            raise ValueError("Positive reference price and shares required")
        dt = datetime.fromisoformat(self.observed_at)
        if dt.tzinfo is None or dt > datetime.now(timezone.utc):
            raise ValueError("Timezone-aware observation timestamp <= now required")
