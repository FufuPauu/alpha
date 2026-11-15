"""Typed assumptions for institutional DCF models."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ModelType(str, Enum):
    GENERAL = "general"
    SAAS = "saas"
    NICHE = "niche"


class DiscountConvention(str, Enum):
    YEAR_END = "year_end"
    MID_YEAR = "mid_year"
    STUB = "stub"


class ValuationMethod(str, Enum):
    WACC = "wacc"
    APV = "apv"
    EVA = "eva"


class Scenario(str, Enum):
    BASE = "base"
    BULL = "bull"
    BEAR = "bear"


class DataSource(str, Enum):
    MANUAL = "manual"
    EXTRACT = "extract"
    N8N = "n8n"
    UPLOAD = "upload"


@dataclass
class NicheSegment:
    name: str
    revenue0: float
    growth: list[float]
    asp0: float = 0.0
    units0: float = 0.0
    use_units: bool = False


@dataclass
class DCFAssumptions:
    """All analyst inputs. Currency units should be consistent (e.g. millions)."""

    company: str = "Demo Co"
    ticker: str = "DEMO"
    currency: str = "USD"
    amount_unit: str = "millions"
    n_years: int = 10
    model_type: ModelType = ModelType.GENERAL
    discount: DiscountConvention = DiscountConvention.MID_YEAR
    method: ValuationMethod = ValuationMethod.WACC
    scenario: Scenario = Scenario.BASE
    source: DataSource = DataSource.MANUAL

    revenue0: float = 1000.0
    growth: list[float] = field(default_factory=lambda: [0.12, 0.10, 0.09, 0.08, 0.07, 0.06, 0.05, 0.04, 0.04, 0.03])
    ebit_margin: list[float] = field(default_factory=lambda: [0.18, 0.19, 0.20, 0.21, 0.21, 0.22, 0.22, 0.22, 0.22, 0.22])
    da_pct_sales: float = 0.04
    capex_pct_sales: float = 0.05
    nwc_pct_sales: float = 0.08
    nwc0: float = 80.0
    deferred_revenue0: float = 40.0
    deferred_revenue_growth: float = 0.06

    mrr0: float = 50.0
    mrr_new: list[float] = field(default_factory=lambda: [8.0] * 10)
    mrr_churn: list[float] = field(default_factory=lambda: [3.0] * 10)
    mrr_expansion: list[float] = field(default_factory=lambda: [2.0] * 10)

    segments: list[NicheSegment] = field(default_factory=list)

    tax_rate: float = 0.25
    rf: float = 0.04
    beta_levered: float = 1.10
    erp: float = 0.02
    country_risk_premium: float = 0.
    kd: float = 0.055
    equity_value_market: float = 8000.0
    debt_value_market: float = 2000.0
    cash: float = 400.0
    gross_debt: float = 2000.0
    lease_pv: float = 250.0
    unfunded_pension: float = 0.0
    minorities: float = 0.0
    associates: float = 0.0
    non_operating_assets: float = 0.0
    da_forecast: list[float] | None = None
    capex_forecast: list[float] | None = None
    nwc_forecast: list[float] | None = None
    scenario_terminal_shift: float = 0.0
    shares_basic: float = 100.0
    options_rsu: float = 5.0
    sbc_proceeds: float = 80.0
    market_price: float = 80.0
    invested_capital0: float = 3500.0

    g_terminal: float = 0.025
    inflation: float = 0.02
    use_nominal: bool = True
    stub_fraction: float = 1.0
    target_d_e: float | None = None
    wacc_override: float | None = None
    ke_override: float | None = None

    nol_balance: float = 0.0
    debt_end: list[float] | None = None

    notes: str = ""
    extract_log: dict[str, Any] = field(default_factory=dict)

    def years(self) -> int:
        return max(1, min(int(self.n_years), 15))

    def pad(self, values: list[float], default: float) -> list[float]:
        n = self.years()
        if not values:
            return [default] * n
        out = list(values[:n])
        while len(out) < n:
            out.append(out[-1])
        return out


def apply_scenario(base: DCFAssumptions) -> DCFAssumptions:
    """Scale growth and margins for bull/bear without mutating the base case."""

    from copy import deepcopy

    model = deepcopy(base)
    if base.scenario == Scenario.BULL:
        model.growth = [g + 0.03 for g in model.pad(model.growth, 0.05)]
        model.ebit_margin = [m + 0.02 for m in model.pad(model.ebit_margin, 0.18)]
        model.g_terminal = model.g_terminal + model.scenario_terminal_shift
    elif base.scenario == Scenario.BEAR:
        model.growth = [max(g - 0.03, -.99) for g in model.pad(model.growth, 0.05)]
        model.ebit_margin = [m - 0.03 for m in model.pad(model.ebit_margin, 0.18)]
        model.g_terminal = model.g_terminal - model.scenario_terminal_shift
    return model
