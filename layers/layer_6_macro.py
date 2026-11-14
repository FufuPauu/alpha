"""Macro scenario adjustment; probability is accepted only with model provenance."""
from dataclasses import replace
from layers.contracts import AnalysisContext, LayerResult
from macro.macro_models import taylor_rate, classify_regime
from valuation.engine import value_model
from valuation.models import Scenario


def run(ctx: AnalysisContext) -> LayerResult:
    macro = ctx.data.get("macro", {})
    required = ("gdp_growth", "pmi", "yield_spread", "inflation", "output_gap", "neutral_real_rate")
    if any(k not in macro for k in required):
        return LayerResult.skipped(6, "Macro", "Faltan indicadores: "+", ".join(k for k in required if k not in macro))
    regime = classify_regime(macro["gdp_growth"], macro["pmi"], macro["yield_spread"])
    if "regime_probability" in macro and not macro.get("probability_model_source"):
        raise ValueError("Regime probability requires a calibrated model source")
    probability = macro.get("regime_probability")
    if probability is not None and not 0 <= probability <= 1:
        raise ValueError("Regime probability outside [0,1]")
    metrics = dict(regime=regime, recession_probability=probability if regime == "Recession" else None,
                   taylor_nominal_rate=taylor_rate(macro["neutral_real_rate"], macro["inflation"], macro.get("inflation_target", .02), macro["output_gap"]),
                   indicators=macro, recession_sector_growth=macro.get("recession_sector_growth"))
    if ctx.data.get("macro_regression"):
        import numpy as np
        import statsmodels.api as sm
        sample = ctx.data["macro_regression"]
        x, y = np.asarray(sample["features"], dtype=float), np.asarray(sample["returns"], dtype=float)
        if x.ndim != 2 or len(y) != len(x) or len(y) < 60 or not np.isfinite(x).all() or not np.isfinite(y).all():
            raise ValueError("Macro HAC regression requires >=60 finite aligned observations")
        fit = sm.OLS(y, sm.add_constant(x)).fit(cov_type="HAC", cov_kwds={"maxlags": sample.get("hac_lags", 3)})
        metrics["macro_ols_hac"] = dict(coefficients=fit.params.tolist(), robust_standard_errors=fit.bse.tolist(),
                                       r_squared=float(fit.rsquared), observations=len(y), source=sample.get("source"))
    target = None
    if ctx.results.get(2) and "base_price" in ctx.results[2].metrics:
        m = ctx.assumptions
        growth_shock = macro.get("recession_growth_shock", -.03) if regime == "Recession" else 0.
        spread = macro.get("recession_wacc_bps", 100.)/10000 if regime == "Recession" else 0.
        adjusted = replace(m, scenario=Scenario.BASE, growth=[g+growth_shock for g in m.growth],
                           wacc_override=ctx.results[3].metrics["wacc"]+spread)
        target = value_model(adjusted).target_price
        metrics.update(growth_shock=growth_shock, wacc_overlay=spread, adjusted_target=target)
    return LayerResult(6, "Macro", confidence=.5*ctx.data_quality, target_price=target, metrics=metrics,
                       warnings=["Régimen por reglas explícitas, no HMM calibrado; parámetros macro no son predicciones.",
                                 "L6 deriva del mismo DCF: no es evidencia independiente."],
                       methodology="Clasificación GDP/PMI/pendiente; regla Taylor nominal; recálculo de conductores y WACC")
