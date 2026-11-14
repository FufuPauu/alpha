"""GARCH estimation and SVI smiles; diagnostics do not certify global arbitrage."""
import numpy as np
from scipy.optimize import least_squares


def fit_garch(closes):
    from arch import arch_model
    closes = np.asarray(closes, dtype=float)
    if len(closes) < 252 or not np.all(closes > 0):
        raise ValueError("GARCH requires >=252 positive closes")
    returns = 100*np.diff(np.log(closes))
    fit = arch_model(returns, mean="Constant", vol="GARCH", p=1, q=1, rescale=False).fit(disp="off", show_warning=False)
    if fit.convergence_flag != 0:
        raise ValueError("GARCH optimizer did not converge")
    p = {k: float(v) for k, v in fit.params.items()}
    if p["alpha[1]"]+p["beta[1]"] >= 1:
        raise ValueError("GARCH is not covariance stationary")
    return dict(parameters_percent_returns=p, conditional_annual_vol=(np.asarray(fit.conditional_volatility)/100*np.sqrt(252)).tolist(),
                forecast_annual_vol=float(np.sqrt(fit.forecast(horizon=1).variance.iloc[-1, 0]*252)/100),
                persistence=p["alpha[1]"]+p["beta[1]"], log_likelihood=float(fit.loglikelihood))


def fit_svi(log_moneyness, implied_vols, time):
    k, iv = np.asarray(log_moneyness, dtype=float), np.asarray(implied_vols, dtype=float)
    if len(k) < 5 or len(np.unique(k)) < 5 or k.shape != iv.shape or time <= 0 or not np.all(iv > 0):
        raise ValueError("SVI requires >=5 distinct strikes and positive IV/time")
    target = iv*iv*time
    def total_variance(params, x):
        a, b, rho, m, sigma = params
        return a+b*(rho*(x-m)+np.sqrt((x-m)**2+sigma*sigma))
    fit = least_squares(lambda p: total_variance(p, k)-target,
                        [float(np.min(target))*.5, .1, -.2, 0., .1],
                        bounds=([0., 1e-8, -.999, -3., 1e-5], [5., 5., .999, 3., 5.]))
    if not fit.success:
        raise ValueError("SVI calibration did not converge")
    a, b, rho, m, sigma = fit.x
    grid = np.linspace(min(k), max(k), 101)
    w = total_variance(fit.x, grid)
    d = grid-m
    wp = b*(rho+d/np.sqrt(d*d+sigma*sigma))
    wpp = b*sigma*sigma/(d*d+sigma*sigma)**1.5
    gatheral = (1-grid*wp/(2*w))**2-(wp*wp/4)*(1/w+.25)+wpp/2
    return dict(parameters=dict(zip(["a", "b", "rho", "m", "sigma"], fit.x.tolist())),
                rmse_total_variance=float(np.sqrt(np.mean(fit.fun**2))),
                butterfly_min_grid=float(np.min(gatheral)),
                butterfly_grid_pass=bool(np.all(gatheral >= -1e-8)),
                time_years=time, grid_k=grid.tolist(), grid_iv=np.sqrt(w/time).tolist(),
                limitation="Finite observed-strike grid only; no global/calendar no-arbitrage certificate")
