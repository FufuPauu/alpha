"""Conditional six-year outcomes for decisions on the current portfolio.

This model evaluates today's alternatives under common stochastic market paths.
It does not emulate future fundamental research, stock discovery or model training.
"""
import numpy as np
from sklearn.covariance import OAS


TRANSITION=np.array([[.96,.015,.015,.01],[.10,.84,.03,.03],
                     [.08,.03,.87,.02],[.15,.05,.05,.75]])
VOLATILITY_MULTIPLIERS=np.array([1.,1.5,1.3,2.])
DRIFT_SHOCKS=np.array([0.,-.08,-.04,-.15])
DEFAULT_HAZARDS=np.array([.001,.01,.005,.03])


def tax_reserve_eur(gains):
    """Vectorized version of the ledger's conservative progressive gain reserve."""
    values=np.maximum(np.asarray(gains,dtype=float),0)
    result=np.zeros_like(values)
    previous=0.
    for ceiling,rate in ((6000,.19),(50000,.21),(200000,.23),(300000,.27),(np.inf,.30)):
        result+=np.maximum(np.minimum(values,ceiling)-previous,0)*rate
        previous=ceiling
    return np.round(result,2)


def liquidation_proceeds(values):
    values=np.asarray(values,dtype=float)
    gross_cents=np.floor(values*.999*100+.5)
    fee_cents=np.maximum(50,np.ceil(gross_cents/1000))
    return np.where(values>0,np.maximum(0,gross_cents-fee_cents)/100,0)


def fit_market_risk(returns, *, sessions_per_year=252):
    values=np.asarray(returns,dtype=float)
    if values.ndim!=2 or len(values)<200 or not np.isfinite(values).all() or np.any(values<=-1):
        raise ValueError("Se requieren al menos 200 intervalos comunes de retornos EUR válidos.")
    covariance=OAS().fit(np.log1p(values)).covariance_*sessions_per_year
    return dict(covariance=covariance,observations=len(values),annual_volatility=np.sqrt(np.diag(covariance)),
        empirical_annual_log_mean=np.log1p(values).mean(axis=0)*sessions_per_year,
        interpretation="Covarianza regularizada OAS de retornos logarítmicos EUR. Las medias históricas se registran para diagnóstico.")


def market_paths(covariance, *, draws=12000,years=6,annual_drift=.06,seed=113,
                 drift_uncertainty=.025,asset_drift_uncertainty=.02,protected_assets=()):
    covariance=np.asarray(covariance,dtype=float)
    if (draws<=10000 or years!=6 or covariance.ndim!=2 or covariance.shape[0]!=covariance.shape[1]
            or not np.isfinite(covariance).all() or not np.allclose(covariance,covariance.T)
            or not np.isfinite(annual_drift) or annual_drift<=-1):
        raise ValueError("Protocolo Monte Carlo inválido. Se requieren más de 10.000 trayectorias y seis años.")
    eigenvalues,eigenvectors=np.linalg.eigh(covariance)
    if eigenvalues.min() < -1e-10:
        raise ValueError("Covarianza no semidefinida positiva.")
    root=eigenvectors*np.sqrt(np.maximum(eigenvalues,0))
    rng=np.random.default_rng(seed)
    assets=len(covariance)
    steps=years*12
    values=np.ones((draws,steps+1,assets),dtype=np.float64)
    regimes=np.zeros(draws,dtype=int)
    dead=np.zeros((draws,assets),dtype=bool)
    common_parameter=rng.normal(0,drift_uncertainty,(draws,1))
    asset_parameter=rng.normal(0,asset_drift_uncertainty,(draws,assets))
    drift=np.log1p(annual_drift)+common_parameter+asset_parameter
    variance=np.diag(covariance)
    for step in range(1,steps+1):
        uniform=rng.random(draws)
        regimes=(uniform[:,None]>np.cumsum(TRANSITION[regimes],axis=1)).sum(axis=1)
        scale=VOLATILITY_MULTIPLIERS[regimes,None]
        shocks=(rng.standard_normal((draws,assets))@root.T)*scale/np.sqrt(12)
        increment=(drift+DRIFT_SHOCKS[regimes,None]-.5*variance*scale**2)/12+shocks
        dead |= rng.random((draws,assets)) < (1-np.exp(-DEFAULT_HAZARDS[regimes,None]/12))
        dead[:,list(protected_assets)]=False
        values[:,step]=np.where(dead,0,values[:,step-1]*np.exp(increment))
    return values


def evaluate_alternatives(paths, *, alternatives,prices,initial_net_nav,benchmark_index,
                          existing_reserve_eur=0.,cash_return=0.):
    prices=np.asarray(prices,dtype=float)
    if not np.isfinite(initial_net_nav) or initial_net_nav<=0 or (prices<=0).any():
        raise ValueError("Capital o precios iniciales inválidos.")
    if paths.ndim!=3 or len(prices)!=paths.shape[2] or not np.isfinite(paths).all() or np.any(paths<0):
        raise ValueError("Trayectorias incompatibles.")
    months=np.arange(paths.shape[1])
    results=[]
    for alternative in alternatives:
        units=np.asarray(alternative["units"],dtype=float)
        basis=np.asarray(alternative["cost_basis_eur"],dtype=float)
        if (units.shape!=prices.shape or basis.shape!=prices.shape or np.any(units<0)
                or np.any(basis<0) or alternative["cash_eur"]<0):
            raise ValueError("Decisión de cartera inválida.")
        invested=units*prices
        cash=alternative["cash_eur"]*(1+cash_return)**(months/12)
        wealth=np.einsum("pti,i->pt",paths,invested)+cash-existing_reserve_eur-alternative.get("extra_reserve_eur",0)
        terminal_assets=paths[:,-1]*invested
        # Adjusted total returns assume dividend reinvestment. Final liquidation
        # is an explicit tax/cost approximation, not a future FIFO replay.
        net_sale=liquidation_proceeds(terminal_assets)
        taxable=np.maximum(net_sale-basis,0).sum(axis=1)
        terminal=net_sale.sum(axis=1)+cash[-1]-existing_reserve_eur-alternative.get("extra_reserve_eur",0)-tax_reserve_eur(taxable)
        relative=terminal/initial_net_nav-1
        annual=np.maximum(terminal/initial_net_nav,0)**(1/6)-1
        peak=np.maximum.accumulate(np.c_[np.full(len(paths),initial_net_nav),wealth],axis=1)
        trace=np.c_[np.full(len(paths),initial_net_nav),wealth]
        drawdown=np.min(trace/peak-1,axis=1)
        # Apply the same terminal liquidation-cost/tax convention to the reference.
        benchmark_initial=(initial_net_nav-max(.50,np.ceil(initial_net_nav/10)/100))/1.001
        benchmark_gross=paths[:,-1,benchmark_index]*benchmark_initial
        benchmark_net=liquidation_proceeds(benchmark_gross)
        benchmark_net-=tax_reserve_eur(np.maximum(benchmark_net-initial_net_nav,0))
        q05=float(np.quantile(relative,.05))
        results.append(dict(id=alternative["id"],draws=len(paths),horizon_years=6,
            mean_terminal_eur=float(terminal.mean()),median_terminal_eur=float(np.median(terminal)),
            mean_total_return=float(relative.mean()),mean_path_cagr=float(annual.mean()),
            cagr_of_mean_terminal=float((terminal.mean()/initial_net_nav)**(1/6)-1),
            median_path_cagr=float(np.median(annual)),
            terminal_eur_quantiles={str(q):float(np.quantile(terminal,q)) for q in (.01,.05,.10,.50,.90,.95,.99)},
            loss_frequency=float(np.mean(relative<0)),
            outperformance_frequency=float(np.mean(terminal>benchmark_net)),
            return_above_twenty_percent_frequency=float(np.mean(relative>.20)),
            mean_monthly_max_drawdown=float(drawdown.mean()),
            mean_total_return_mc_se=float(relative.std(ddof=1)/np.sqrt(len(relative))),
            es95_loss=float(-relative[relative<=q05].mean()),
            interpretation="Distribución condicionada al modelo y a la decisión inicial, incluyendo liquidación final aproximada."))
    base=next((result for result in results if result["id"]=="HOLD_CURRENT"),None)
    if base:
        for result in results:
            result["mean_increment_vs_hold_eur"]=result["mean_terminal_eur"]-base["mean_terminal_eur"]
    return results
