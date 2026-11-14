"""Quantitative diagnostics on dated prices, with out-of-sample baselines.

Market-return scenarios are deliberately separate from DCF valuation uncertainty.
"""
import numpy as np
import pandas as pd
from scipy.stats import skew,kurtosis,chi2
from scipy.special import xlogy
from validation.predictive_quality import predictive_quality
from financial_core.risk import loss_risk


def dependence_adjusted_sharpe(returns,rf=.03,annualization=252,lags=None):
    """Historical excess-return Sharpe with Bartlett Newey-West long-run risk.

    HAC is a bandwidth-sensitive stationary long-run proxy, not a calibrated
    confidence interval or a guarantee against regime shifts. The IID diagnostic
    is returned alongside it so annualization assumptions stay visible.
    """
    x=np.asarray(returns,dtype=np.float64)
    if x.ndim!=1 or len(x)<3 or not np.isfinite(x).all() or not np.isfinite(rf) or rf<=-1:
        raise ValueError("At least three finite simple returns and annual effective Rf > -100% required")
    if not isinstance(annualization,(int,np.integer)) or isinstance(annualization,bool) or annualization<1:
        raise ValueError("Positive integer observations per year required")
    if lags is None:lags=min(len(x)-2,max(1,int(np.floor(4*(len(x)/100)**(2/9)))))
    if not isinstance(lags,(int,np.integer)) or isinstance(lags,bool) or not 0<=lags<len(x):
        raise ValueError("HAC lag must be an integer in 0..observations-1")
    periodic_rf=float(np.expm1(np.log1p(rf)/annualization))
    excess=x-periodic_rf;centered=excess-excess.mean();n=len(x)
    gamma0=float(centered@centered/n)
    long_run=gamma0
    for k in range(1,lags+1):
        long_run+=2*(1-k/(lags+1))*float(centered[k:]@centered[:-k]/n)
    sample_variance=float(np.var(excess,ddof=1))
    iid=float(excess.mean()*np.sqrt(annualization/sample_variance)) if sample_variance>1e-24 else None
    hac=float(excess.mean()*np.sqrt(annualization/long_run)) if long_run>1e-24 else None
    lag1=float(np.corrcoef(x[:-1],x[1:])[0,1]) if np.std(x[:-1])>1e-12 and np.std(x[1:])>1e-12 else None
    return dict(status="MEASURED" if hac is not None else "UNDEFINED_VARIANCE",sharpe_iid=iid,sharpe_hac=hac,lags=int(lags),
                observations=n,annualization=int(annualization),periodic_risk_free_rate=periodic_rf,
                risk_free_basis="Constant annual effective hurdle applied across the sample; no dated historical cash-return series was supplied",
                lag1_autocorrelation=lag1,long_run_variance=max(0.,float(long_run)),
                variance_inflation=float(long_run/gamma0) if gamma0>1e-24 else None,
                definition="Annualized mean excess simple return / sqrt(annualization × Bartlett Newey-West long-run daily variance)",
                qualification="Historical stationary long-run diagnostic; bandwidth-sensitive, not a forecast, confidence bound, DSR or proof of alpha")


def clean_history(history):
    frame=pd.DataFrame(history)
    if not {"date","close"}<=set(frame):raise ValueError("Dated closing prices required")
    frame=frame.copy()
    frame["date"]=pd.to_datetime(frame["date"],utc=True,errors="coerce").dt.normalize()
    frame["close"]=pd.to_numeric(frame["close"],errors="coerce")
    if frame["date"].isna().any() or not np.isfinite(frame["close"]).all() or (frame["close"]<=0).any():
        raise ValueError("Invalid dates or nonpositive/nonfinite prices")
    if frame["date"].duplicated().any():raise ValueError("Duplicate daily observations; reconcile source first")
    if (frame.date>pd.Timestamp.now(tz="UTC").normalize()+pd.Timedelta(days=1)).any():raise ValueError("Future market observations")
    return frame.sort_values("date").reset_index(drop=True)


def market_statistics(history,*,spot=None,rf=.03,benchmark=None,seed=42,paths=5000,horizon=63):
    if not np.isfinite(rf) or rf<=-1 or spot is not None and (not np.isfinite(spot) or spot<=0):
        raise ValueError("Finite annual effective Rf > -100% and positive finite scenario spot required")
    if not isinstance(horizon,(int,np.integer)) or not isinstance(paths,(int,np.integer)) or not 1<=horizon<=252 or not 100<=paths<=20000:
        raise ValueError("Unsupported scenario dimensions")
    frame=clean_history(history)
    if len(frame)<61:return dict(status="INSUFFICIENT_HISTORY",observations=len(frame),reason="At least 61 dated observations required")
    p=frame.close.to_numpy(float)
    gaps=frame.date.diff().dt.total_seconds().dropna()/86400
    observed_per_year=(len(frame)-1)/max((frame.date.iloc[-1]-frame.date.iloc[0]).days/365.25,1/365.25)
    if gaps.median()>3 or observed_per_year<150 or gaps.max()>14:
        return dict(status="IRREGULAR_SERIES_REVIEW",observations=len(frame),
                    median_calendar_gap=float(gaps.median()),max_calendar_gap=float(gaps.max()),
                    reason="Daily-session risk requires a daily trading history; sparse/weekly prices must not be annualized with 252")
    simple=p[1:]/p[:-1]-1
    logs=np.log1p(simple)
    # Unexplained raw splits, unit changes and bad ticks invalidate estimates.
    discontinuities=np.where(abs(simple)>.5)[0]
    if len(discontinuities):
        return dict(status="STRUCTURAL_BREAK_REVIEW",observations=len(frame),
                    dates=frame.date.iloc[discontinuities+1].astype(str).tolist(),reason="Daily move above 50%; reconcile split/units before quantitative estimates")
    period_years=(frame.date.iloc[-1]-frame.date.iloc[0]).total_seconds()/(365.25*86400)
    daily_rf=np.expm1(np.log1p(rf)/252)
    excess=simple-daily_rf
    std=float(np.std(simple,ddof=1))
    downside=float(np.sqrt(np.mean(np.minimum(excess,0)**2)))
    dd=p/np.maximum.accumulate(p)-1
    sharpe=dependence_adjusted_sharpe(simple,rf=rf)
    metrics=dict(observations=len(frame),start=frame.date.iloc[0].date().isoformat(),end=frame.date.iloc[-1].date().isoformat(),
        cagr=float((p[-1]/p[0])**(1/period_years)-1),annualized_volatility=float(np.std(logs,ddof=1)*np.sqrt(252)),
        annualized_arithmetic_return=float(simple.mean()*252),max_drawdown=float(dd.min()),
        sharpe=sharpe["sharpe_hac"],sharpe_hac=sharpe["sharpe_hac"],sharpe_iid=sharpe["sharpe_iid"],
        sharpe_definition=sharpe["definition"],
        sortino=float(excess.mean()/downside*np.sqrt(252)) if downside>1e-12 else None,
        skew=float(skew(simple,bias=False)) if std>1e-12 else None,
        excess_kurtosis=float(kurtosis(simple,bias=False)) if std>1e-12 else None,
        rf=rf,annualization=252,risk_free_definition=sharpe["risk_free_basis"],volatility_definition="Sample log-return standard deviation × sqrt(252); distinct from HAC long-run Sharpe risk",
        drawdown_definition="Closing-price drawdown; intraday peaks/troughs and margin liquidation are not observed")
    loss=-simple[-252:]
    tail={}
    for level in (.95,.99):
        risk=loss_risk(-loss,level)
        tail[str(level)]=dict(var=risk["var_loss"],expected_shortfall=risk["expected_shortfall_loss"],
                             **{k:risk[k] for k in ("observations","tail_observations","effective_tail_mass","definition")},
                             unit="fraction of long position, one trading session")
    # Rolling one-day VaR: threshold uses only the previous 252 returns.
    exceptions=[]
    for idx in range(252,len(simple)):
        threshold=loss_risk(simple[idx-252:idx],.95)["var_loss"]
        exceptions.append(bool(-simple[idx]>threshold))
    coverage=dict(status="INSUFFICIENT_HISTORY",observations=len(exceptions))
    if len(exceptions)>=126:
        n,x=len(exceptions),sum(exceptions);phat=x/n
        log_null=float(xlogy(x,.05)+xlogy(n-x,.95))
        log_fit=float(xlogy(x,phat)+xlogy(n-x,1-phat))
        statistic=max(0.,-2*(log_null-log_fit))
        coverage=dict(status="MEASURED",observations=n,exceptions=x,expected_exception_fraction=.05,
                      observed_exception_fraction=phat,kupiec_lr=statistic,p_value=float(chi2.sf(statistic,1)),
                      note="Unconditional coverage only; does not certify conditional risk or future performance")
    regression=None
    if benchmark:
        b=clean_history(benchmark)
        # Align price levels first. Aligning independently-computed returns by
        # their end date pairs different holding intervals around holidays.
        aligned=frame[["date","close"]].merge(b[["date","close"]],on="date",suffixes=("_asset","_benchmark"))
        aligned["returns"]=aligned.close_asset.pct_change()
        aligned["benchmark"]=aligned.close_benchmark.pct_change()
        aligned=aligned.dropna().tail(756)
        if len(aligned) and (abs(aligned.benchmark)>.5).any():
            regression=dict(status="STRUCTURAL_BREAK_REVIEW",reason="Benchmark has an unexplained move above 50%; reconcile corporate actions before beta")
        elif len(aligned)>=126 and aligned.benchmark.std()>1e-12:
            x=aligned.benchmark.to_numpy();y=aligned.returns.to_numpy()
            design=np.column_stack([np.ones(len(x)),x]);coef=np.linalg.lstsq(design,y,rcond=None)[0]
            residual=y-design@coef
            regression=dict(beta=float(coef[1]),alpha_daily=float(coef[0]),correlation=float(np.corrcoef(x,y)[0,1]) if y.std()>1e-12 else None,
                r_squared=float(1-residual.var()/y.var()) if y.var()>0 else None,observations=len(x),
                note="Common close-to-close intervals; historical market-model regression, not CAPM expected return or a prediction")
    # Price scenarios use short horizons and centered observed log innovations.
    sample=logs[-504:]-float(logs[-504:].mean())
    rng=np.random.default_rng(seed);block=5
    starts=rng.integers(0,len(sample)-block+1,size=(paths,int(np.ceil(horizon/block))))
    indices=(starts[:,:,None]+np.arange(block)).reshape(paths,-1)[:,:horizon]
    simulated=(p[-1] if spot is None else spot)*np.exp(np.cumsum(sample[indices],axis=1))
    if not np.isfinite(simulated).all():raise ValueError("Scenario scale exceeds finite numerical range")
    fan=np.quantile(simulated,[.05,.25,.5,.75,.95],axis=0)
    # Non-overlapping 21-session targets, tested strictly after a 504-session warmup.
    actual,mean_pred,trend_pred=[],[],[]
    for idx in range(504,len(p)-21,21):
        past=np.diff(np.log(p[:idx+1]))
        actual.append(float(p[idx+21]/p[idx]-1))
        mean_pred.append(float(np.expm1(past[-252:].mean()*21)))
        trend_pred.append(float(np.expm1(past[-63:].mean()*21)))
    prediction=dict(status="NO_VALIDATED_DIRECTION",horizon_sessions=21,observations=len(actual),models=[])
    if len(actual)>=3:
        for name,predictions in [("Historical mean 252",mean_pred),("Trend 63",trend_pred)]:
            quality=predictive_quality(actual,predictions,np.zeros(len(actual)),block_length=3,seed=seed,trials=2)
            prediction["models"].append(dict(name=name,**quality))
        prediction["note"]="Fixed baselines and non-overlapping targets; multiple model comparison and external validation remain necessary. No price target is issued."
    return dict(status="OK",metrics=metrics,tail_risk=tail,var_backtest=coverage,benchmark_regression=regression,
                dependence_diagnostics=sharpe,
                validation_scope=dict(data_vintage="Current provider-adjusted history; original PIT corporate-action vintages and delisted universe not supplied",
                    execution="Descriptive close-to-close diagnostics only; no tradable historical fills, liquidity, intraday drawdown or margin simulation"),
                rolling_drawdown=dd.tolist(),prediction_diagnostics=prediction,
                scenarios=dict(horizon_sessions=horizon,paths=paths,session=list(range(1,horizon+1)),fan=fan.tolist(),
                    definition="Five-session block bootstrap of centered historical log returns; zero mean log innovation. This is not a price martingale or expected-price forecast; arithmetic mean can rise through convexity.",seed=seed),
                warnings=["Historical risk estimates may change with regime. Empirical tails have limited observations.",
                          "Sharpe uses a HAC long-run variance proxy; its IID counterpart is also reported. Neither is a Deflated Sharpe Ratio.",
                          "Adjusted historical prices and non-overlapping tests do not establish point-in-time data integrity or survivorship-free performance.",
                          "DCF value distributions and equity return scenarios measure different quantities and are not combined."])
