"""Seeded vectorized DCF uncertainty with convergence checkpoints, plus P-GBM."""
import numpy as np
from layers.contracts import AnalysisContext, LayerResult
from financial_core.dcf_sampling import DcfSampler, quantile_precision


def simulate(ctx, count):
    sampler = DcfSampler(ctx)
    return sampler.draw(count), sampler.rejected


def run(ctx: AnalysisContext) -> LayerResult:
    if 2 not in ctx.results or "base_price" not in ctx.results[2].metrics:
        return LayerResult.skipped(4, "Monte Carlo", "Falta DCF-FCFF válido")
    if ctx.assumptions.model_type.value != "general":
        return LayerResult.skipped(4, "Monte Carlo", "Simulación vectorizada solo para conductores generales")
    cfg, m = ctx.config, ctx.assumptions
    count, rounds, samples = cfg.simulations, [], []
    sampler = DcfSampler(ctx)
    for _ in range(cfg.max_validation_rounds):
        samples.append(sampler.draw(count-sampler.drawn))
        prices, rejected = np.concatenate(samples), sampler.rejected
        if len(prices) < count*.8:
            raise ValueError("Más de 20% de draws inválidos: revisar WACC y crecimiento")
        relative_se = float(prices.std(ddof=1)/np.sqrt(len(prices))/max(abs(prices.mean()), 1e-12))
        precision = quantile_precision(prices,cfg.numerical_quantile_half_width)
        rounds.append(dict(simulations=count, accepted=len(prices), rejected=rejected, relative_mean_se=relative_se,
                           numerical_quantile_ci95=precision,
                           converged=relative_se <= cfg.numerical_mc_relative_se and all(v["converged"] for v in precision.values())))
        if rounds[-1]["converged"] or count >= 500_000:
            break
        count = min(count*2, 500_000)
    count = sampler.drawn
    q = np.quantile(prices, [.05, .1, .25, .5, .75, .9, .95])
    metrics = dict(percentiles=dict(zip(["p05", "p10", "p25", "p50", "p75", "p90", "p95"], q.tolist())),
                   mean=float(prices.mean()), std=float(prices.std()), lower_tail_price_mean=float(prices[prices <= q[0]].mean()),
                   fragility=float(np.mean(prices < m.market_price)), numerical_checkpoints=rounds,
                   rejected_fraction=rejected/count, price_samples=prices[:5000].tolist(),
                   sample_note="Primeros 5000 draws exportados; estadísticas usan todos los aceptados",
                   target_range=[float(q[0]), float(q[-1])],
                   uncertainties=dict(growth_sd=cfg.growth_sigma, margin_sd=cfg.margin_sigma,
                                      wacc_sd=cfg.wacc_sigma, terminal_growth_sd=cfg.terminal_growth_sigma),
                   correlation=sampler.assumed_correlation.tolist(),
                   correlation_definition="Input dependence before growth flooring, rejection and optional tail clipping; not realized market-return correlation")
    metrics.update(sampling_distribution=cfg.mc_distribution, computed_draws=sampler.drawn, max_batch=sampler.max_batch,
        student_df=cfg.mc_student_df if cfg.mc_distribution=="student_t" else None,
        shock_cap_sd=cfg.mc_shock_cap_sd if cfg.mc_distribution=="student_t" else None,
        clipped_shock_fraction=sampler.clipped/sampler.drawn,
        input_growth_floored_fraction=sampler.growth_floored/sampler.drawn,
        numerical_quantile_note="IC95 del error de muestreo de cuantiles, relativo a max(|media|,1); no intervalo predictivo")
    metrics["conditional_domain"]=dict(minimum_wacc_minus_g=.001,growth_floor=-.95,note="Distribution conditioned on WACC − g > 10 bps; growth below −95% is floored. These modelling guards change the assumed distribution.")
    # Wilson interval describes Monte Carlo sampling error only, conditional on the assumed model.
    n=len(prices); p=metrics['fragility']; z=1.959963984540054
    center=(p+z*z/(2*n))/(1+z*z/n)
    radius=z*np.sqrt(p*(1-p)/n+z*z/(4*n*n))/(1+z*z/n)
    metrics['fragility_sampling_ci95']=[float(max(0,center-radius)),float(min(1,center+radius))]
    metrics['calibration_diagnostics']=dict(
        numerical_convergence=bool(rounds[-1]['converged']),
        driver_calibration=ctx.data.get('dcf_calibration_status',{'status':'ASSUMED_INPUT_DISTRIBUTION'}),
        rates_calibration='ASSUMED_WACC_AND_TERMINAL_G_SIGMAS',
        predictive_validation='NOT_ESTABLISHED',
        uncertainty_scope='Conditional model values, not probabilities of future stock returns',
        fragility_ci_scope='Sampling uncertainty only; excludes model and data error')
    closes = np.asarray(ctx.data.get("closes", []), dtype=float)
    if len(closes) >= 60 and np.all(closes > 0):
        returns = np.diff(np.log(closes))
        sigma = float(np.std(returns, ddof=1)*np.sqrt(252))
        mu = float(np.mean(returns)*252+sigma**2/2)
        metrics.update(realized_vol=sigma,historical_drift_estimate=mu,
                       market_projection_status="NOT_PREDICTED: historical drift is not extrapolated as a 5-year forecast")
    if cfg.mc_distribution=="historical_bootstrap":
        residuals=np.asarray(ctx.data.get("dcf_driver_calibration",{}).get("residuals",[]),dtype=float)
        metrics["uncertainties"].update(growth_sd=None,margin_sd=None,
            historical_growth_residual_sd=float(residuals[:,0].std(ddof=1)),
            historical_margin_residual_sd=float(residuals[:,1].std(ddof=1)),
            historical_shock_scale=cfg.mc_historical_shock_scale,
            note="Bootstrap uses observed paired residuals and explicit shock scale; normal growth/margin sigmas do not describe its realized distribution")
        metrics.update(driver_calibration=ctx.data.get("dcf_driver_calibration"),historical_persistence=cfg.mc_historical_persistence,
            financial_shock_source="Paired annual residual blocks; not an equity-return model")
    warnings = ["Distribuciones de inputs asumidas; no son intervalos predictivos calibrados.",
                "NOL inicial se utiliza y descuenta por trayectoria; no se simulan caducidad ni límites fiscales jurisdiccionales ni nuevas pérdidas compensables."]
    if cfg.mc_distribution == "student_t":
        warnings.append("Student-t multivariante normalizada antes de winsorizar a ±"+str(cfg.mc_shock_cap_sd)+"σ: colas y correlaciones realizadas cambian con recorte y rechazo; no es calibración histórica.")
    if ctx.data.get("enable_garch"):
        try:
            from financial_core.volatility import fit_garch
            metrics["garch"] = fit_garch(closes)
        except (ImportError, ValueError) as exc:
            warnings.append(f"GARCH no disponible: {exc}")
    if cfg.mc_distribution=="historical_bootstrap":
        warnings.append("Growth/margen conservan pares históricos; su dependencia con WACC/g se asume independiente. La matriz de inputs no certifica correlaciones realizadas tras rechazo o floor de crecimiento.")
    elif "dcf_correlation" not in ctx.data:
        warnings.append("Sin correlación empírica: se asume independencia, no se presenta como calibrada.")
    if not rounds[-1]["converged"]:
        warnings.append("No converge al objetivo de error numérico: revisar incertidumbres.")
    return LayerResult(4, "Monte Carlo", confidence=(.65 if rounds[-1]["converged"] else .3)*ctx.data_quality,
                       target_price=float(q[3]), metrics=metrics, warnings=warnings,
                       methodology="Conductores financieros según distribución declarada; dominio condicionado a WACC−g>10bps; NOL por trayectoria; no es distribución de precios bursátiles futuros")
