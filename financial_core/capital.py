"""Single implementation of CAPM, Hamada and market-weighted WACC."""
from dataclasses import dataclass
import math


def hamada_unlever(beta_l: float, tax: float, d_e: float) -> float:
    return beta_l / (1 + (1-tax)*d_e)


def hamada_relever(beta_u: float, tax: float, d_e: float) -> float:
    return beta_u * (1 + (1-tax)*d_e)


def wacc_cost(ke: float, kd: float, e: float, d: float, tax: float) -> float:
    if not all(math.isfinite(x) for x in (ke, kd, e, d, tax)) or e <= 0 or d < 0 or not 0 <= tax <= 1:
        raise ValueError("WACC requires positive market equity, nonnegative debt and tax in [0,1]")
    return (e*ke+d*kd*(1-tax))/(e+d)


@dataclass(frozen=True)
class WaccInputs:
    risk_free_rate: float
    equity_risk_premium: float
    beta_levered: float
    cost_of_debt: float
    market_equity: float
    market_debt: float
    tax_rate: float
    target_de: float | None = None
    country_risk_premium: float = 0.
    size_premium: float = 0.
    specific_premium: float = 0.

    def calculate(self) -> dict[str, float]:
        vals = [v for v in self.__dict__.values() if v is not None]
        if not all(math.isfinite(v) for v in vals) or self.market_equity <= 0 or self.market_debt < 0:
            raise ValueError("Invalid capital inputs")
        if self.equity_risk_premium < 0 or self.cost_of_debt < 0 or not 0 <= self.tax_rate <= 1:
            raise ValueError("Invalid ERP, debt cost or tax")
        current = self.market_debt/self.market_equity
        target = current if self.target_de is None else self.target_de
        if target < 0:
            raise ValueError("Target D/E must be nonnegative")
        beta_u = hamada_unlever(self.beta_levered, self.tax_rate, current)
        beta = hamada_relever(beta_u, self.tax_rate, target)
        ke = self.risk_free_rate + beta*self.equity_risk_premium + self.country_risk_premium + self.size_premium + self.specific_premium
        return dict(ke=ke, kd=self.cost_of_debt, beta_u=beta_u, beta_l=beta,
                    ke_u=self.risk_free_rate+beta_u*self.equity_risk_premium+self.country_risk_premium+self.size_premium+self.specific_premium,
                    wacc=wacc_cost(ke, self.cost_of_debt, 1., target, self.tax_rate))
