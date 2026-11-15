"""Aligned historical portfolio analytics; no pairwise covariance or implicit FX.

Ledoit-Wolf shrinkage improves numerical conditioning without inventing returns.
Expected returns below are historical arithmetic estimates, never forecasts.
"""
import numpy as np
import pandas as pd
from scipy.optimize import minimize,OptimizeResult
from sklearn.covariance import LedoitWolf

from financial_core.market_statistics import clean_history,dependence_adjusted_sharpe
from financial_core.risk import loss_risk


def evaluate_matrix(histories, weights=None, *, currencies=None, days=1260, rf=.03,max_weight=None):
    tickers = list(histories)
    n = len(tickers)
    if not 2 <= n <= 15 or len(set(tickers)) != n:
        raise ValueError("Se requieren entre 2 y 15 activos distintos")
    if not 126 <= days <= 5040 or not np.isfinite(rf) or rf <= -1:
        raise ValueError("Ventana 126..5040 sesiones y tasa finita > -100%")
    if max_weight is not None and (not np.isfinite(max_weight) or not 0<max_weight<=1 or n*max_weight<1-1e-10):
        raise ValueError("Límite por activo debe permitir pesos long-only que sumen 1")
    series = []
    for ticker, history in histories.items():
        frame = clean_history(history).tail(days+1)
        returns = frame.set_index("date").close.pct_change(fill_method=None).dropna()
        if (returns.abs() > .5).any():
            raise ValueError(ticker+": salto diario >50%; revisar splits/unidades")
        series.append(frame.set_index("date").close.rename(ticker))
    # Join prices BEFORE differencing, so each asset has identical start/end dates.
    prices = pd.concat(series, axis=1, join="inner").dropna().tail(days+1)
    if len(prices)>1:
        gaps=prices.index.to_series().diff().dt.total_seconds().dropna()/86400
        annual_count=(len(prices)-1)/max((prices.index[-1]-prices.index[0]).days/365.25,1/365.25)
        if gaps.median()>3 or gaps.max()>14 or annual_count<150:
            raise ValueError("Historial común no diario: no se anualiza automáticamente con 252")
    aligned = prices.pct_change(fill_method=None).dropna()
    if len(aligned) < max(126, 10*n):
        raise ValueError("Historial común insuficiente: mínimo 126 retornos fechados y 10 por activo")
    x = aligned.to_numpy(np.float64)
    if not np.isfinite(x).all() or (x.std(axis=0, ddof=1) < 1e-10).any():
        raise ValueError("Serie constante/no finita: no permite riesgo y correlación fiables")
    raw = np.cov(x, rowvar=False, ddof=1)*252
    fitted = LedoitWolf(assume_centered=False).fit(x)
    cov = fitted.covariance_*252
    corr = np.corrcoef(x, rowvar=False)
    eigen, vectors = np.linalg.eigh(cov)
    residual = float(np.linalg.norm(cov@vectors-vectors*eigen)/max(np.linalg.norm(cov),1e-30))
    tol = max(float(eigen[-1]),1)*1e-12
    if eigen[0] < -tol or not np.allclose(cov, cov.T, atol=tol) or residual > 1e-10:
        raise ValueError("La matriz no supera simetría/PSD/descomposición espectral")
    w = np.full(n,1/n) if weights is None else np.asarray(weights,float)
    if w.shape != (n,) or not np.isfinite(w).all() or (w < 0).any() or w.sum()>1+1e-8 or w.sum()<=0:
        raise ValueError("Pesos long-only finitos: suma positiva hasta 1; el resto es efectivo sin remunerar")
    cash_weight=max(0.,1-float(w.sum()))
    mean = x.mean(axis=0)*252
    same_currency = bool(currencies) and len({currencies.get(t) for t in tickers}) == 1 and all(currencies.get(t) for t in tickers)
    variance = float(w@cov@w)
    vol = np.sqrt(variance)
    contributions = w*(cov@w)/vol
    cap=1. if max_weight is None else float(max_weight)
    violates=bool(np.any(w>cap+1e-8))
    concentration=dict(maximum_weight=float(w.max()),herfindahl=float(w@w),effective_assets=float(1/(w@w)),
        configured_max_weight=None if max_weight is None else cap,status="POLICY_BREACH" if violates else "NO_CAP_CONFIGURED" if max_weight is None else "WITHIN_CONFIGURED_CAP",
        qualification="Long-only is not a concentration limit; sector/factor/counterparty caps require corresponding classifications and exposures")
    checks = [dict(check="Simetría",status="PASS",error=float(np.max(abs(cov-cov.T)))),
              dict(check="Semidefinida positiva",status="PASS",minimum_eigenvalue=float(eigen[0])),
              dict(check="Reconstrucción espectral",status="PASS",relative_error=residual),
              dict(check="Suma de contribuciones = volatilidad",status="PASS" if np.isclose(contributions.sum(),vol,atol=1e-10) else "FAIL")]
    if max_weight is not None:
        checks.append(dict(check="Límite de concentración",status="WARNING" if violates else "PASS",
                           detail="Peso actual supera el límite declarado" if violates else "Pesos actuales dentro del límite declarado"))
    common = dict(tickers=tickers, weights=w.tolist(), cash_weight=cash_weight,cash_policy='Residual cash, zero return; no implicit normalization or cash interest', observations=len(x),
                  start=aligned.index[0].date().isoformat(),end=aligned.index[-1].date().isoformat(),
                  correlation=corr.tolist(), covariance=cov.tolist(),sample_covariance=raw.tolist(),
                  covariance_method="Ledoit-Wolf on complete aligned daily returns, annualized ×252",
                  shrinkage=float(fitted.shrinkage_),eigenvalues=eigen.tolist(),eigenvectors=vectors.tolist(),
                  condition_number=float(np.linalg.cond(cov)),checks=checks,
                  normalized_prices=dict(dates=[d.date().isoformat() for d in prices.index],
                      series={t:(100*prices[t]/prices[t].iloc[0]).tolist() for t in tickers}),
                  currencies=currencies or {},rf=rf,concentration=concentration,
                  alignment=dict(method="Common dated price endpoints before returns; no forward-fill or zero holiday returns",
                    annualization=252,common_intervals_per_calendar_year=float(annual_count),
                    same_instant_closes_verified=False,qualification="Daily date labels do not establish simultaneous closes or intraday publication times"),
                  optimization_policy=dict(long_only=True,max_weight=None if max_weight is None else cap,return_input="Historical arithmetic sample means; not forecasts",cash_policy='Frontier fully invested in risky assets; supplied portfolio may retain cash'),
                  warnings=["Retornos y covarianzas históricos; no son previsiones de rentabilidad.",
                            "Coincidencia de fecha no implica mismo instante de cierre; posible sesgo por husos horarios.",
                            "La frontera usa medias muestrales inestables y límites long-only; no constituye una asignación recomendada."])
    if not same_currency:
        return dict(common,status="LOCAL_CURRENCY_ONLY",portfolio=None,frontier=[],
                    reason="Divisas distintas o desconocidas: correlaciones en moneda local. Se requieren series FX para agregar riesgo de cartera.")
    portfolio_returns=x@w
    risk={str(c):loss_risk(portfolio_returns,c) for c in (.95,.99)}
    expected=float(w@mean)
    initial=np.full(n,1/n)
    if np.isclose(n*cap,1,atol=1e-12,rtol=0):
        gmv=OptimizeResult(success=True,x=initial,message="Unique fully invested allocation under the configured cap")
    else:
        gmv=minimize(lambda z:float(z@cov@z),initial,jac=lambda z:2*cov@z,
                     bounds=[(0,cap)]*n,constraints=[dict(type="eq",fun=lambda z:z.sum()-1,jac=lambda z:np.ones(n))],
                     method="SLSQP",options=dict(ftol=1e-12,maxiter=500))
    frontier=[]
    if gmv.success:
        # Maximal feasible mean under the same cap, not the unattainable best asset.
        maximum_weights=np.zeros(n);remaining=1.
        for j in np.argsort(mean)[::-1]:
            maximum_weights[j]=min(cap,remaining);remaining-=maximum_weights[j]
            if remaining<=1e-12:break
        spread=float(maximum_weights@mean-gmv.x@mean)
        if spread<=1e-10:
            frontier.append(dict(historical_return=float(gmv.x@mean),volatility=float(np.sqrt(gmv.x@cov@gmv.x)),weights=gmv.x.tolist()))
        for target in ([] if spread<=1e-10 else np.linspace(float(gmv.x@mean),float(maximum_weights@mean),25)):
            fit=minimize(lambda z:float(z@cov@z),gmv.x,jac=lambda z:2*cov@z,bounds=[(0,cap)]*n,
                constraints=[dict(type="eq",fun=lambda z:z.sum()-1,jac=lambda z:np.ones(n)),
                             dict(type="eq",fun=lambda z,t=target:float(z@mean-t),jac=lambda z:mean)],
                method="SLSQP",options=dict(ftol=1e-11,maxiter=500))
            if fit.success and abs(fit.x.sum()-1)<1e-7 and abs(fit.x@mean-target)<1e-7 and fit.x.min()>-1e-7 and fit.x.max()<=cap+1e-7:
                frontier.append(dict(historical_return=float(fit.x@mean),volatility=float(np.sqrt(fit.x@cov@fit.x)),weights=fit.x.tolist()))
    principal=[]
    for j in np.argsort(eigen)[::-1][:min(n,3)]:
        shock=vectors[:,j]*np.sqrt(max(0,eigen[j])/252)*3
        principal.append(dict(component=int(n-j),explained_variance=float(eigen[j]/eigen.sum()),
                              shock_returns=shock.tolist(),portfolio_return=float(w@shock),
                              qualification="±3 desviaciones en un componente diario; dirección arbitraria, sin probabilidad asignada"))
    dependence=dependence_adjusted_sharpe(portfolio_returns,rf=rf)
    # Same volatilities, correlation moved toward +1: a transparent scenario,
    # not an estimated regime probability or a claim that every crisis is equal.
    asset_vol=np.sqrt(np.diag(cov));single_factor=np.outer(asset_vol,asset_vol)
    stressed=.2*cov+.8*single_factor
    stressed_vol=float(np.sqrt(w@stressed@w))
    joint_loss=-3*asset_vol/np.sqrt(252)
    stress=dict(correlation_mixture=.8,covariance=stressed.tolist(),annualized_volatility=stressed_vol,
                volatility_ratio=stressed_vol/vol,daily_joint_shock=joint_loss.tolist(),portfolio_daily_return=float(w@joint_loss),
                definition="80% correlation-one covariance plus 20% fitted covariance, same marginal vols; simultaneous -3 daily sigma shock. Scenario assumptions only, no probability assigned")
    portfolio=dict(currency=currencies[tickers[0]],historical_return=expected,annualized_volatility=float(vol),
                   historical_sharpe=dependence["sharpe_hac"],historical_sharpe_iid=dependence["sharpe_iid"],
                   dependence_diagnostics=dependence,correlation_stress=stress,risk_contributions=contributions.tolist(),
                   risk_contribution_weights=(contributions/vol).tolist(),daily_tail_risk=risk,
                   principal_stresses=principal,minimum_variance_weights=gmv.x.tolist() if gmv.success else None,
                   policy_status="REVIEW_REQUIRED" if violates else "WITHIN_CONFIGURED_CAP" if max_weight is not None else "NO_CAP_CONFIGURED")
    return dict(common,status="OK",portfolio=portfolio,frontier=frontier)
