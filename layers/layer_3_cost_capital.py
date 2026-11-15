"""Independent CAPM/WACC layer; FF5 uses supplied aligned observations."""
import numpy as np
from financial_core.capital import WaccInputs
from layers.contracts import AnalysisContext, LayerResult


def capital_inputs(model) -> WaccInputs:
    return WaccInputs(model.rf, model.erp, model.beta_levered, model.kd,
                      model.equity_value_market, model.debt_value_market, model.tax_rate, model.target_d_e,country_risk_premium=model.country_risk_premium)


def run(ctx: AnalysisContext) -> LayerResult:
    m, cfg = ctx.assumptions, ctx.config
    inputs = capital_inputs(m)
    values = inputs.calculate()
    rng = np.random.default_rng(cfg.seed)
    samples = []
    for rf, erp, beta, kd in zip(rng.normal(m.rf, .005, 1000),
                                rng.normal(m.erp, .005, 1000),
                                rng.normal(m.beta_levered, .1, 1000),
                                rng.normal(m.kd, .005, 1000)):
        samples.append(WaccInputs(float(rf), max(float(erp), 0.), float(beta), max(float(kd), 0.),
                                 m.equity_value_market, m.debt_value_market, m.tax_rate, m.target_d_e,country_risk_premium=m.country_risk_premium).calculate()["wacc"])
    warnings = [('ERP documentado por país; domicilio es una aproximación a exposición económica.' if ctx.data.get('equity_premium_input',{}).get('mode')=='DOCUMENTED_COUNTRY_PROXY' else 'ERP manual del analista.')+' Dispersión WACC con incertidumbres ilustrativas, no confianza predictiva.']
    values.update(rf=m.rf, erp=m.erp,country_risk_premium=m.country_risk_premium,erp_input=ctx.data.get('equity_premium_input'), wacc_p05=float(np.quantile(samples, .05)),
                  wacc_p95=float(np.quantile(samples, .95)), wacc_samples=samples,
                  target_de=m.target_d_e, uncertainty_assumptions={"rf_sd": .005, "erp_sd": .005, "beta_sd": .1, "kd_sd": .005})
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
    return LayerResult(3, "Coste de capital", confidence=.9*ctx.data_quality, metrics=values,
                       warnings=warnings, methodology="CAPM + Hamada; WACC con pesos de mercado objetivo; 1000 draws seed fijo")
