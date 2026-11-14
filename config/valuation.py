"""Research policy. ERP is an analyst assumption, never a promised error rate."""
from dataclasses import dataclass, field
import math


@dataclass(frozen=True)
class ValuationConfig:
    equity_risk_premium: float = .02
    erp_reference: float = .055
    simulations: int = 50_000
    seed: int = 42
    numerical_mc_relative_se: float = .02
    max_validation_rounds: int = 3
    mc_batch_size: int = 8192
    mc_distribution: str = "normal"
    mc_student_df: float = 7.
    mc_shock_cap_sd: float = 6.
    numerical_quantile_half_width: float = .05
    mc_historical_persistence: float = .25
    mc_historical_shock_scale: float = 1.
    scenario_probabilities: dict[str, float] = field(default_factory=lambda: {"bear": .25, "base": .5, "bull": .25})
    exit_multiple: float | None = None
    layer_weights: dict[int, float] = field(default_factory=lambda: {0: .05, 1: .2, 2: .3, 4: .15, 6: .1, 7: .1, 8: 0.})
    bot_weights: tuple[float, ...] = (.3, .2, .2, .1, .1, .1)
    subjective_weight: float = .1
    subjective_upside_scale: float = .1
    multiples_tolerance: float = .35
    mc_tolerance: float = .2
    growth_sigma: float = .03
    margin_sigma: float = .02
    wacc_sigma: float = .01
    terminal_growth_sigma: float = .005
    include_derived_valuations: bool = False
    blend_subjective_prices: bool = False

    def __post_init__(self):
        if not 100 <= self.simulations <= 500_000 or not 1 <= self.max_validation_rounds <= 5:
            raise ValueError("Simulations 100..500000; validation rounds 1..5")
        if not 128 <= self.mc_batch_size <= 65536 or self.mc_distribution not in {"normal", "student_t","historical_bootstrap"} or not 0<=self.mc_historical_persistence<=1:
            raise ValueError("MC batch 128..65536; distribution normal/student_t")
        if not math.isfinite(self.mc_historical_shock_scale) or not 0<=self.mc_historical_shock_scale<=5:
            raise ValueError("Historical financial shock scale must be finite in [0,5]")
        if not math.isfinite(self.mc_student_df) or self.mc_student_df <= 2 or not 2 <= self.mc_shock_cap_sd <= 10 or not 0 < self.numerical_quantile_half_width <= .5:
            raise ValueError("Invalid tail or numerical quantile assumptions")
        if set(self.scenario_probabilities) != {"bear", "base", "bull"}:
            raise ValueError("Exactly bear/base/bull probabilities required")
        if any(not math.isfinite(v) or v < 0 for v in self.scenario_probabilities.values()) or not math.isclose(sum(self.scenario_probabilities.values()), 1.):
            raise ValueError("Scenario probabilities must sum to 1")
        if any(not math.isfinite(w) or w < 0 for w in self.layer_weights.values()) or sum(self.layer_weights.values()) <= 0:
            raise ValueError("Nonnegative layer weights with positive total required")
        if len(self.bot_weights) != 6 or any(w < 0 or not math.isfinite(w) for w in self.bot_weights) or not math.isclose(sum(self.bot_weights), 1.):
            raise ValueError("Six bot weights must sum to 1")
        if not 0 <= self.equity_risk_premium <= .5 or not 0 < self.numerical_mc_relative_se <= .1:
            raise ValueError("Invalid ERP or numerical tolerance")
        if not 0 <= self.subjective_weight < 1 or not 0 <= self.subjective_upside_scale <= 1:
            raise ValueError("Subjective weight must be in [0,1) and scale in [0,1]")
        if any(not math.isfinite(v) or v < 0 for v in (self.growth_sigma, self.margin_sigma, self.wacc_sigma, self.terminal_growth_sigma)):
            raise ValueError("Finite nonnegative uncertainty required")
