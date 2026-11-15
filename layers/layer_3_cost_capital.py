"""Independent CAPM/WACC layer; FF5 uses supplied aligned observations."""
import numpy as np
from dataclasses import replace
from financial_core.capital import WaccInputs
from layers.contracts import AnalysisContext, LayerResult


def capital_inputs(model) -> WaccInputs:
    return WaccInputs(model.rf, model.erp, model.beta_levered, model.kd,
                      model.equity_value_market, model.debt_value_market, model.tax_rate, model.target_d_e,country_risk_premium=model.country_risk_premium)


def run(ctx: AnalysisContext) -> LayerResult:
    m = ctx.assumptions
    inputs = capital_inputs(m)
    values = inputs.calculate()
    sensitivities = []
    for driver, step in (("risk_free_rate", .01), ("equity_risk_premium", .01),
                         ("beta_levered", .25), ("cost_of_debt", .01),
                         ("country_risk_premium", .01)):
        for direction in (-1, 1):
            shocked = getattr(inputs, driver)+direction*step
            if driver in {"equity_risk_premium", "cost_of_debt", "country_risk_premium"} and shocked < 0:
                continue
            scenario = replace(inputs, **{driver: shocked}).calculate()
            sensitivities.append(dict(driver=driver, shock=direction*step, input_value=shocked,
                                      wacc=scenario["wacc"], delta_wacc=scenario["wacc"]-values["wacc"]))
    warnings = ["One-factor WACC stresses are sensitivity scenarios, not forecast confidence intervals."]
    debt_input = ctx.data.get('cost_of_debt_input', {})
    if debt_input.get('mode') == 'UNVALIDATED_FALLBACK':
        warnings.append('Kd is an unvalidated Rf+200bps fallback: issuer credit review required.')
    values.update(rf=m.rf, erp=m.erp, country_risk_premium=m.country_risk_premium,
                  erp_input=ctx.data.get('equity_premium_input'), target_de=m.target_d_e,
                  cost_of_debt_input=debt_input, capital_benchmarks=ctx.data.get('capital_benchmarks', {}),
                  sensitivity_scenarios=sensitivities,
                  uncertainty_status='NOT_STATISTICALLY_CALIBRATED',
                  uncertainty_assumptions={"method": "One-factor explicit stresses; no arbitrary probability distribution"})
    ff = ctx.data.get("ff5")
    if ff:
        x = np.asarray(ff["factors"], dtype=float)
        y = np.asarray(ff["excess_returns"], dtype=float)
        premiums = np.asarray(ff["expected_annual_premiums"], dtype=float)
        if x.ndim != 2 or x.shape[1] != 5 or len(y) != len(x) or len(y) < 60 or premiums.shape != (5,) or not np.all(np.isfinite(x)) or not np.all(np.isfinite(y)):
            raise ValueError("FF5 requires >=60 aligned observations, five factors and annual expected premiums")
        design = np.column_stack([np.ones(len(x)), x])
        if np.linalg.matrix_rank(design) < 6:
            raise ValueError("FF5 rank deficient")
        fit = np.linalg.lstsq(design, y, rcond=None)[0]
        values.update(ff5_betas=fit[1:].tolist(), ff5_alpha_per_observation=float(fit[0]),
                      ke_ff5=float(m.rf+fit[1:]@premiums))
    else:
        warnings.append("FF5 no ejecutado: faltan factores alineados y primas esperadas.")
    return LayerResult(3, "Coste de capital", confidence=(.45 if debt_input.get("mode")=="UNVALIDATED_FALLBACK" else .7)*ctx.data_quality, metrics=values,
                       warnings=warnings, methodology="CAPM + Hamada; WACC con pesos de mercado objetivo; sensibilidades deterministas sin probabilidades inventadas")
